import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from typing import Annotated
from uuid import uuid4

import httpx
import pytest
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from pet_manager.api import auth, main
from pet_manager.api.auth import AccountIdentity, require_account
from pet_manager.api.db import get_session
from pet_manager.api.idempotency import WriteRoute, retryable
from pet_manager.api.models import WriteReceipt

TOKEN = "a" * 43
OTHER_TOKEN = "b" * 43
SESSION_INVALID = {
    "code": "session_invalid",
    "params": {},
    "detail": "Missing, invalid or expired session",
}
SERVICE_UNAVAILABLE = {
    "code": "account_service_unavailable",
    "params": {},
    "detail": "The account service cannot be reached",
}
Account = Annotated[AccountIdentity, Depends(require_account)]
Database = Annotated[Session, Depends(get_session)]


def bearer(token=TOKEN):
    return {"Authorization": f"Bearer {token}"}


def account_response(account_id=7, name="Aki"):
    return httpx.Response(200, json={"id": account_id, "display_name": name, "ui_locale": "ja"})


class StockStub:
    def __init__(self, monkeypatch):
        self.requests = []
        self.clients = []
        self.options = []
        self.reply = lambda _request: account_response()
        original = httpx.AsyncClient

        def create_client(**options):
            client = original(transport=httpx.MockTransport(self.send), **options)
            self.clients.append(client)
            self.options.append(options)
            return client

        monkeypatch.setattr(main.httpx, "AsyncClient", create_client)

    def send(self, request):
        self.requests.append(request)
        return self.reply(request)


@pytest.fixture
def stock(monkeypatch):
    return StockStub(monkeypatch)


@pytest.fixture
def session_app(app, stock):
    @app.get("/private")
    def home(account: Account, db: Database):
        return {"id": account.id, "display_name": account.display_name, "db_id": db.info["account_id"]}

    return app


@pytest.fixture
def session_client(session_app):
    with TestClient(session_app) as client:
        yield client


def test_one_client_for_the_app_with_timeouts_and_no_proxy(session_app, stock, monkeypatch):
    monkeypatch.setenv("STOCK_MANAGER_URL", "https://stock-manager.test/prefix/")
    with TestClient(session_app) as client:
        assert client.get("/health").status_code == 200
        assert stock.requests == []
        response = client.get("/private", headers=bearer())
        assert response.status_code == 200
        assert response.json() == {"id": 7, "display_name": "Aki", "db_id": 7}
        assert client.get("/private", headers=bearer(OTHER_TOKEN)).status_code == 200
        assert len(stock.clients) == 1
        assert not stock.clients[0].is_closed

    assert stock.clients[0].is_closed
    assert stock.options[0]["follow_redirects"] is False
    assert stock.options[0]["trust_env"] is False
    assert [str(request.url) for request in stock.requests] == [
        "https://stock-manager.test/prefix/api/account",
        "https://stock-manager.test/prefix/api/account",
    ]
    assert [request.headers["Authorization"] for request in stock.requests] == [
        f"Bearer {TOKEN}",
        f"Bearer {OTHER_TOKEN}",
    ]
    for request in stock.requests:
        assert request.method == "GET"
        assert request.extensions["timeout"]["connect"] == 2
        assert request.extensions["timeout"]["read"] == 5


@pytest.mark.parametrize("value", [
    None,
    "",
    "Basic " + TOKEN,
    "Bearer",
    "Bearer " + "a" * 42,
    "Bearer " + "a" * 44,
    "Bearer " + "a" * 42 + "=",
    "Bearer " + "a" * 42 + "+",
    "Bearer " + "a" * 42 + "/",
    "Bearer " + TOKEN + " other",
])
def test_missing_or_malformed_bearer_stays_local(session_client, stock, value):
    headers = {} if value is None else {"Authorization": value}
    response = session_client.get("/private", headers=headers)
    assert response.status_code == 401
    assert response.json() == SESSION_INVALID
    assert stock.requests == []


def test_lowercase_scheme_and_base64url_symbols_are_accepted(session_client, stock):
    token = "A" * 41 + "-_"
    response = session_client.get("/private", headers={"Authorization": f"bearer {token}"})
    assert response.status_code == 200
    assert stock.requests[0].headers["Authorization"] == f"Bearer {token}"


@pytest.mark.parametrize("account_id", [1, 2**31 - 1])
def test_account_id_bounds_are_inclusive(session_client, stock, account_id):
    stock.reply = lambda _request: account_response(account_id)
    response = session_client.get("/private", headers=bearer())
    assert response.status_code == 200
    assert response.json()["db_id"] == account_id


@pytest.mark.parametrize("body", [
    {"display_name": "Aki"},
    {"id": 7},
    {"id": True, "display_name": "Aki"},
    {"id": 7.0, "display_name": "Aki"},
    {"id": "7", "display_name": "Aki"},
    {"id": 0, "display_name": "Aki"},
    {"id": 2**31, "display_name": "Aki"},
    {"id": 7, "display_name": None},
    {"id": 7, "display_name": ""},
    {"id": 7, "display_name": "  "},
    [{"id": 7, "display_name": "Aki"}],
])
def test_malformed_account_json_is_503(session_client, stock, body):
    stock.reply = lambda _request: httpx.Response(200, json=body)
    response = session_client.get("/private", headers=bearer())
    assert response.status_code == 503
    assert response.json() == SERVICE_UNAVAILABLE


@pytest.mark.parametrize("status", [200, 401])
def test_invalid_json_is_503(session_client, stock, status):
    stock.reply = lambda _request: httpx.Response(status, content=b"not json")
    response = session_client.get("/private", headers=bearer())
    assert response.status_code == 503
    assert response.json() == SERVICE_UNAVAILABLE


@pytest.mark.parametrize("status", [201, 204, 302, 401, 403, 404, 429, 500, 503])
def test_other_statuses_are_503_without_following_redirects(session_client, stock, caplog, status):
    stock.reply = lambda _request: httpx.Response(
        status,
        headers={"Location": f"https://other.test/{TOKEN}"},
        json={"code": "upstream_error", "detail": TOKEN},
        extensions={"reason_phrase": TOKEN.encode()},
    )
    with caplog.at_level(logging.INFO):
        response = session_client.get("/private", headers=bearer())
    assert response.status_code == 503
    assert response.json() == SERVICE_UNAVAILABLE
    assert len(stock.requests) == 1
    assert TOKEN not in caplog.text
    assert [record.getMessage() for record in caplog.records if record.name == auth.__name__] == [
        f"Account service returned an unusable response: {status}",
    ]


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ReadTimeout, httpx.ConnectTimeout, httpx.InvalidURL])
def test_transport_errors_are_sanitized(session_client, stock, caplog, error):
    def fail(_request):
        raise error(f"untrusted message contains {TOKEN}")

    stock.reply = fail
    response = session_client.get("/private", headers=bearer())
    assert response.status_code == 503
    assert response.json() == SERVICE_UNAVAILABLE
    assert len(stock.requests) == 1
    assert TOKEN not in caplog.text
    assert [record.getMessage() for record in caplog.records if record.name == auth.__name__] == [
        f"Account service request failed: {error.__name__}",
    ]
    assert all(record.exc_info is None for record in caplog.records if record.name == auth.__name__)


@pytest.mark.parametrize(("upstream_status", "upstream_code", "status", "payload"), [
    (401, "session_invalid", 401, SESSION_INVALID),
    (503, "session_invalid", 503, SERVICE_UNAVAILABLE),
])
def test_failures_are_not_cached(session_client, stock, upstream_status, upstream_code, status, payload):
    stock.reply = lambda _request: httpx.Response(
        upstream_status, json={"code": upstream_code, "detail": TOKEN},
    )
    for _ in range(2):
        response = session_client.get("/private", headers=bearer())
        assert response.status_code == status
        assert response.json() == payload
    assert len(stock.requests) == 2

    stock.reply = lambda _request: account_response()
    assert session_client.get("/private", headers=bearer()).status_code == 200
    assert len(stock.requests) == 3


def test_ttl_starts_on_receipt_and_does_not_slide(session_client, stock, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(auth, "monotonic", lambda: now[0])

    def receive(_request):
        now[0] = 100.0
        return account_response()

    stock.reply = receive
    assert session_client.get("/private", headers=bearer()).status_code == 200
    stock.reply = lambda _request: httpx.Response(503)
    for instant in (100, 159.99):
        now[0] = instant
        assert session_client.get("/private", headers=bearer()).status_code == 200
        assert len(stock.requests) == 1

    now[0] = 160
    response = session_client.get("/private", headers=bearer())
    assert response.status_code == 503
    assert response.json() == SERVICE_UNAVAILABLE
    assert len(stock.requests) == 2


def test_capacity_prunes_expired_entries_before_evicting_oldest(
    session_app, session_client, stock, monkeypatch,
):
    assert auth._CACHE_LIMIT == 10_000
    monkeypatch.setattr(auth, "_CACHE_LIMIT", 3)
    now = [0]
    monkeypatch.setattr(auth, "monotonic", lambda: now[0])
    tokens = [character * 43 for character in "abcdef"]

    def get(index):
        response = session_client.get("/private", headers=bearer(tokens[index]))
        assert response.status_code == 200

    get(0)
    get(1)
    now[0] = 30
    get(2)
    assert len(session_app.state.account_service._cache) == 3
    now[0] = 60
    get(3)
    assert len(session_app.state.account_service._cache) == 2
    get(4)
    get(2)
    assert len(stock.requests) == 5

    get(5)
    get(2)
    assert len(stock.requests) == 7
    assert len(session_app.state.account_service._cache) == 3
    assert all(isinstance(key, bytes) and len(key) == 32 for key in session_app.state.account_service._cache)


def test_no_database_checkout_until_stock_manager_returns(session_app, session_client, stock, migrated_database):
    events = []

    @session_app.get("/private-with-query")
    def lookup(account: Account, db: Database):
        db.execute(select(1))
        return {"id": account.id}

    def checkout(*_args):
        events.append("checkout")

    def receive(_request):
        events.append("received")
        return account_response()

    stock.reply = receive
    event.listen(migrated_database, "checkout", checkout)
    try:
        response = session_client.get("/private-with-query", headers=bearer())
    finally:
        event.remove(migrated_database, "checkout", checkout)
    assert response.status_code == 200
    assert events == ["received", "checkout", "checkout"]


def test_overlapping_authentication_does_not_block_another_account(session_app, stock):
    first_waiting = Event()
    release_first = Event()

    async def receive(request):
        if request.headers["Authorization"] == f"Bearer {TOKEN}":
            first_waiting.set()
            assert await asyncio.to_thread(release_first.wait, 10)
            return account_response(7, "Aki")
        return account_response(8, "Rui")

    stock.reply = receive
    with TestClient(session_app) as client, ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(client.get, "/private", headers=bearer())
        try:
            assert first_waiting.wait(10)
            second = pool.submit(client.get, "/private", headers=bearer(OTHER_TOKEN))
            assert second.result(timeout=5).json()["id"] == 8
        finally:
            release_first.set()
        assert first.result(timeout=10).json()["id"] == 7


def test_authentication_scopes_receipts_and_never_forwards_cookies(
    session_app, session_client, stock, migrated_database,
):
    router = APIRouter(route_class=WriteRoute)
    writes = []

    @router.post("/private-write", status_code=201)
    @retryable
    def write(account: Account, db: Database):
        assert db.info["account_id"] == account.id
        writes.append(account.id)
        db.commit()
        return {"id": account.id}

    def profile(request):
        assert "Cookie" not in request.headers
        account_id = 7 if request.headers["Authorization"] == f"Bearer {TOKEN}" else 8
        response = account_response(account_id)
        response.headers["Set-Cookie"] = "session=upstream-cookie"
        return response

    stock.reply = profile
    session_app.include_router(router)
    key = {"Idempotency-Key": str(uuid4())}
    denied = session_client.post("/private-write", headers=key)
    assert denied.status_code == 401
    assert denied.json() == SESSION_INVALID
    assert not stock.requests
    with migrated_database.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(WriteReceipt)) == 0

    for token, account_id in ((TOKEN, 7), (OTHER_TOKEN, 8), (TOKEN, 7), (OTHER_TOKEN, 8)):
        result = session_client.post("/private-write", headers={**key, **bearer(token)})
        assert result.status_code == 201
        assert result.json() == {"id": account_id}

    assert writes == [7, 8]
    assert len(stock.requests) == 2
    with migrated_database.connect() as connection:
        receipts = connection.execute(select(WriteReceipt.account_id, WriteReceipt.request_key)).all()
    assert set(receipts) == {(7, key["Idempotency-Key"]), (8, key["Idempotency-Key"])}


@pytest.mark.parametrize("value", [
    None,
    "",
    "   ",
    "private-config-value",
    "ftp://private-config-value.test",
    "https://private-config-value@stock.test",
    "https://:private-config-value@stock.test",
    "https://@stock.test",
    "https://stock.test/?key=private-config-value",
    "https://stock.test?",
    "https://stock.test#private-config-value",
    "https://stock.test:private-config-value",
    "https://stock.test/private-config-value with whitespace",
    "https://stock.test:0/private-config-value",
    "http:///private-config-value",
    "https://[private-config-value",
])
def test_invalid_configuration_blocks_startup_without_echoing_value(app, monkeypatch, value):
    if value is None:
        monkeypatch.delenv("STOCK_MANAGER_URL")
    else:
        monkeypatch.setenv("STOCK_MANAGER_URL", value)
    with pytest.raises(RuntimeError, match="STOCK_MANAGER_URL") as caught:
        with TestClient(app):
            pytest.fail("Application accepted an invalid Stock Manager URL")
    assert "private-config-value" not in str(caught.value)
    assert caught.value.__context__ is None
