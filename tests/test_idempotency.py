from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Lock, local
from typing import Annotated
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import APIRouter, Depends, Header, Request
from fastapi.testclient import TestClient
from pydantic import BaseModel
from pymysql.err import OperationalError as MySQLOperationalError
from sqlalchemy import Column, Integer, MetaData, String, Table, event, func, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from starlette.responses import JSONResponse, Response

from pet_manager.api import idempotency
from pet_manager.api.db import get_session
from pet_manager.api.errors import APIError
from pet_manager.api.idempotency import WriteRoute, retryable
from pet_manager.api.models import WriteReceipt, utcnow

writes = Table(
    "test_writes", MetaData(),
    Column("id", Integer, primary_key=True),
    Column("value", String(64), nullable=False),
)


class WriteBody(BaseModel):
    value: str


class PublicWrite(BaseModel):
    id: int
    value: str


def fake_account(
    db: Annotated[Session, Depends(get_session)],
    account: Annotated[int | None, Header(alias="X-Test-Account")] = None,
) -> None:
    if account is not None:
        db.info["account_id"] = account


@pytest.fixture
def key():
    return {"Idempotency-Key": str(uuid4()), "X-Test-Account": "1"}


@pytest.fixture
def write_client(app, client, migrated_database):
    writes.create(migrated_database)
    router = APIRouter(route_class=WriteRoute, dependencies=[Depends(fake_account)])

    @router.post("/writes/{target}", status_code=201, response_model=PublicWrite)
    @router.patch("/writes/{target}", status_code=201, response_model=PublicWrite)
    @retryable
    def create(request: Request, body: WriteBody, db: Annotated[Session, Depends(get_session)]):
        result = db.execute(writes.insert().values(value=body.value))
        failure = request.headers.get("X-Test-Failure")
        if failure == "raise":
            raise APIError(409, "test_conflict", "Rejected")
        if failure == "return":
            return JSONResponse({"rejected": True}, status_code=409)
        db.commit()
        return {"id": result.inserted_primary_key[0], "value": body.value, "private": "filtered"}

    @router.delete("/writes/{target}", status_code=204)
    @retryable
    async def empty(db: Annotated[Session, Depends(get_session)]):
        db.execute(writes.insert().values(value="empty"))
        db.commit()
        return Response(status_code=204)

    app.include_router(router)
    try:
        yield client
    finally:
        writes.drop(migrated_database)


def write(client, headers, *, method="POST", path="/writes/1", value="before"):
    return client.request(method, path, headers=headers, json={"value": value})


def count(engine, table=writes):
    with engine.connect() as connection:
        return connection.scalar(select(func.count()).select_from(table))


def test_201_replays_public_response(write_client, key, migrated_database):
    first = write(write_client, key)
    replay = write(write_client, key)
    assert first.status_code == replay.status_code == 201
    assert set(first.json()) == {"id", "value"}
    assert first.json()["value"] == "before"
    assert replay.content == first.content
    assert "Idempotency-Replayed" not in first.headers
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert count(migrated_database) == 1


def test_204_replays_empty_response(write_client, key, migrated_database):
    first = write_client.delete("/writes/1", headers=key)
    replay = write_client.delete("/writes/1", headers=key)
    assert first.status_code == replay.status_code == 204
    assert first.content == replay.content == b""
    assert "content-type" not in replay.headers
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert count(migrated_database) == 1


@pytest.mark.parametrize(("method", "path", "value", "headers"), [
    ("POST", "/writes/1", "after", {}),
    ("PATCH", "/writes/1", "before", {}),
    ("POST", "/writes/2", "before", {}),
    ("POST", "/writes/1?view=1", "before", {}),
    ("POST", "/writes/1", "before", {"X-Space-Id": "1"}),
])
def test_fingerprint_rejects_changes(
    write_client, key, migrated_database, method, path, value, headers,
):
    assert write(write_client, key).status_code == 201
    response = write(write_client, key | headers, method=method, path=path, value=value)
    assert response.status_code == 422
    assert response.json()["code"] == "idempotency_key_reused"
    assert count(migrated_database) == 1


def test_two_accounts_can_use_the_same_key(write_client, key, migrated_database):
    second_account = key | {"X-Test-Account": "2"}
    first = write(write_client, key)
    second = write(write_client, second_account)
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] != second.json()["id"]
    for headers, original in [(key, first), (second_account, second)]:
        replay = write(write_client, headers)
        assert replay.status_code == 201
        assert replay.headers["Idempotency-Replayed"] == "true"
        assert replay.json() == original.json()
    assert count(migrated_database) == 2
    assert count(migrated_database, WriteReceipt) == 2


@pytest.mark.parametrize("invalid", ["", "invalid", "4C46C9D5-1601-444A-9C97-A439CE5A420D", uuid4().hex])
def test_invalid_key(write_client, invalid, migrated_database):
    response = write(write_client, {"Idempotency-Key": invalid, "X-Test-Account": "1"})
    assert response.status_code == 422
    assert response.json()["code"] == "idempotency_key_invalid"
    assert count(migrated_database) == count(migrated_database, WriteReceipt) == 0


def test_write_without_key_still_runs(write_client, migrated_database):
    assert write(write_client, {"X-Test-Account": "1"}).status_code == 201
    assert count(migrated_database) == 1
    assert count(migrated_database, WriteReceipt) == 0


def test_missing_account_is_a_programming_error(write_client, key, migrated_database, caplog):
    response = write(write_client, {"Idempotency-Key": key["Idempotency-Key"]})
    assert response.status_code == 500
    assert response.json()["code"] == "internal_error"
    assert "Idempotent writes require an integer db.info['account_id']" in caplog.text
    assert count(migrated_database) == count(migrated_database, WriteReceipt) == 0


@pytest.mark.parametrize("failure", ["raise", "return"])
def test_failed_write_rolls_back_and_releases_key(write_client, key, migrated_database, failure):
    response = write(write_client, key | {"X-Test-Failure": failure})
    assert response.status_code == 409
    assert count(migrated_database) == count(migrated_database, WriteReceipt) == 0
    assert write(write_client, key, value="new").status_code == 201
    assert count(migrated_database) == count(migrated_database, WriteReceipt) == 1


def test_applied_write_with_unsaved_response(write_client, key, migrated_database, monkeypatch):
    def fail(db, receipt_id, response):
        raise RuntimeError("response storage failed")

    with monkeypatch.context() as patch:
        patch.setattr(idempotency, "_save_response", fail)
        assert write(write_client, key).status_code == 201

    retry = write(write_client, key)
    assert retry.status_code == 409
    assert retry.json()["code"] == "request_already_applied"
    assert count(migrated_database) == count(migrated_database, WriteReceipt) == 1


def test_expired_key_can_be_reused(write_client, key, migrated_database):
    first = write(write_client, key)
    assert first.status_code == 201
    with migrated_database.begin() as connection:
        old_id = connection.scalar(select(WriteReceipt.id))
        connection.execute(update(WriteReceipt).values(created_at=utcnow() - timedelta(days=7)))

    reused = write(write_client, key, value="new")
    assert reused.status_code == 201
    assert reused.json()["value"] == "new"
    assert reused.json()["id"] != first.json()["id"]
    assert "Idempotency-Replayed" not in reused.headers
    assert count(migrated_database) == 2
    assert count(migrated_database, WriteReceipt) == 1
    with migrated_database.connect() as connection:
        assert connection.scalar(select(WriteReceipt.id)) != old_id


@pytest.mark.parametrize("database", ["file"], indirect=True)
@pytest.mark.parametrize(("requests", "scenario"), [
    (2, "fresh"),
    (6, "first_write_rolls_back"),
    (6, "expired_key"),
])
def test_simultaneous_requests_execute_once(write_client, key, migrated_database, requests, scenario):
    if scenario == "expired_key":
        with migrated_database.begin() as connection:
            connection.execute(WriteReceipt.__table__.insert().values(
                id=str(uuid4()),
                account_id=1,
                request_key=key["Idempotency-Key"],
                fingerprint="0" * 64,
                status_code=201,
                response_json={"value": "expired"},
                created_at=utcnow() - timedelta(days=8),
            ))

    barrier = Barrier(requests, timeout=15)
    connections = set()
    lock = Lock()
    worker = local()
    business_attempts = 0

    def synchronize_claim(connection, _cursor, statement, _params, _context, _many):
        upsert = " ON DUPLICATE KEY UPDATE " in statement or " ON CONFLICT " in statement
        if statement.startswith("INSERT INTO write_receipts") and upsert:
            # All workers must reach their first upsert with separate connections.
            # A retry on the same worker must not wait at the barrier again.
            if not getattr(worker, "entered", False):
                worker.entered = True
                with lock:
                    connections.add(connection.connection.dbapi_connection)
                barrier.wait()

    def fail_first_write(_connection, _cursor, statement, _params, _context, _many):
        nonlocal business_attempts
        if statement.startswith("INSERT INTO test_writes"):
            with lock:
                business_attempts += 1
                first_write = business_attempts == 1
            if first_write and scenario == "first_write_rolls_back":
                raise APIError(409, "test_conflict", "Rejected")

    event.listen(migrated_database, "before_cursor_execute", synchronize_claim)
    event.listen(migrated_database, "after_cursor_execute", fail_first_write)
    try:
        with ThreadPoolExecutor(max_workers=requests) as pool:
            futures = [pool.submit(write, write_client, key) for _ in range(requests)]
            responses = [future.result(timeout=30) for future in futures]
    finally:
        event.remove(migrated_database, "before_cursor_execute", synchronize_claim)
        event.remove(migrated_database, "after_cursor_execute", fail_first_write)

    assert len(connections) == requests
    assert count(migrated_database) == count(migrated_database, WriteReceipt) == 1
    expected_failures = int(scenario == "first_write_rolls_back")
    assert business_attempts == 1 + expected_failures
    outcomes = [(response.status_code, response.json()) for response in responses]
    assert all(response.status_code in (201, 409) for response in responses), outcomes

    applied = [
        response for response in responses
        if response.status_code == 201 and "Idempotency-Replayed" not in response.headers
    ]
    assert len(applied) == 1, outcomes
    original = applied[0].json()
    failures = 0
    for response in responses:
        if response.status_code == 201:
            assert response.json() == original
            if response is not applied[0]:
                assert response.headers["Idempotency-Replayed"] == "true"
        elif response.json()["code"] == "test_conflict":
            failures += 1
        else:
            assert response.json()["code"] == "request_already_applied"
    assert failures == expected_failures

    replay = write(write_client, key)
    assert replay.status_code == 201
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == original


@pytest.mark.parametrize(("dialect", "error_code", "attempts"), [
    ("mysql", 1213, 4),
    ("mysql", 1205, 1),
    ("mysql", 1305, 1),
    ("sqlite", 1213, 1),
])
def test_claim_retry_limit_and_error_filter(app, key, dialect, error_code, attempts):
    db = Mock(spec=Session)
    db.info = {"account_id": 1}
    db.get_bind.return_value.dialect.name = dialect
    error = OperationalError(None, None, MySQLOperationalError(error_code, "Claim failed"))
    db.execute.side_effect = error
    app.dependency_overrides[get_session] = lambda: db
    router = APIRouter(route_class=WriteRoute)
    business = Mock()

    @router.post("/claim")
    @retryable
    def create(db: Annotated[Session, Depends(get_session)]):
        return business()

    app.include_router(router)
    with TestClient(app) as client:
        if attempts == 4:
            response = write(client, key, path="/claim")
            assert response.status_code == 500
            assert response.json() == {"code": "internal_error", "params": {}, "detail": "Internal server error"}
        else:
            with pytest.raises(OperationalError) as caught:
                write(client, key, path="/claim")
            assert caught.value is error

    assert db.execute.call_count == attempts
    assert db.rollback.call_count == (4 if attempts == 4 else 0)
    business.assert_not_called()


@pytest.mark.parametrize(("payload", "expected"), [(Response, b""), (lambda: JSONResponse(None), b"null")])
def test_empty_200_and_json_null_replay(app, client, key, payload, expected):
    router = APIRouter(route_class=WriteRoute, dependencies=[Depends(fake_account)])

    @router.post("/payload")
    @retryable
    def route(db: Annotated[Session, Depends(get_session)]):
        db.commit()
        return payload()

    app.include_router(router)
    first = client.post("/payload", headers=key)
    replay = client.post("/payload", headers=key)
    assert first.status_code == replay.status_code == 200
    assert first.content == replay.content == expected
    assert replay.headers["Idempotency-Replayed"] == "true"


def test_startup_prunes_only_expired_receipts(write_client, key, migrated_database, app):
    assert write(write_client, key).status_code == 201
    with migrated_database.begin() as connection:
        connection.execute(update(WriteReceipt).values(created_at=utcnow() - timedelta(days=8)))
    fresh = key | {"Idempotency-Key": str(uuid4())}
    assert write(write_client, fresh).status_code == 201

    with TestClient(app) as restarted:
        assert restarted.get("/health").status_code == 200

    with migrated_database.connect() as connection:
        assert connection.scalars(select(WriteReceipt.request_key)).all() == [fresh["Idempotency-Key"]]
    assert count(migrated_database) == 2
