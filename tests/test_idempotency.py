from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Lock
from typing import Annotated
from uuid import uuid4

import pytest
from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel
from sqlalchemy import Column, Integer, MetaData, String, Table, event, func, select, update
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
def test_simultaneous_requests_execute_once(write_client, key, migrated_database):
    barrier = Barrier(2, timeout=10)
    connections = set()
    lock = Lock()

    def synchronize_claim(connection, _cursor, statement, _params, _context, _many):
        if statement.startswith("INSERT INTO write_receipts"):
            with lock:
                connections.add(connection.connection.dbapi_connection)
            barrier.wait()

    event.listen(migrated_database, "before_cursor_execute", synchronize_claim)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(write, write_client, key)
            second = pool.submit(write, write_client, key)
            responses = [first.result(timeout=20), second.result(timeout=20)]
    finally:
        event.remove(migrated_database, "before_cursor_execute", synchronize_claim)

    assert len(connections) == 2
    assert count(migrated_database) == count(migrated_database, WriteReceipt) == 1
    applied, other = sorted(responses, key=lambda response: "Idempotency-Replayed" in response.headers)
    if applied.status_code == 409:
        applied, other = other, applied
    assert applied.status_code == 201, applied.text
    assert "Idempotency-Replayed" not in applied.headers
    if other.status_code == 201:
        assert other.headers["Idempotency-Replayed"] == "true"
        assert other.json() == applied.json()
    else:
        assert other.status_code == 409, other.text
        assert other.json()["code"] == "request_already_applied"
    replay = write(write_client, key)
    assert replay.status_code == 201
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == applied.json()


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
    from fastapi.testclient import TestClient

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
