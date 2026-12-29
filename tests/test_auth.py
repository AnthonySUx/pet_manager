"""Check local sessions and shared account service exchanges through real HTTP routes."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event
from uuid import uuid4

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker
from sqlalchemy import event

from conftest import ACCOUNT_KEY, NOTIFY_KEYS, SERVICE_ID, seed_account, subject
from pet_manager.api.auth import token_hash
from pet_manager.api.main import create_app
from pet_manager.api.models import Account, AccountSession, DeletedSubject, Member, Space, WriteReceipt
from test_spaces import data, error

_LOGIN = "/api/auth/session"
_CONFIG = "/api/auth/config"
_REDEEM = "/internal/v1/grants/redeem"
_STATUS = "/internal/v1/accounts/status"
_NOTIFY = "/api/internal/account-changed"
_CLOCK_START = datetime(2026, 8, 8, 8)
_BODY = {"code": "c" * 43, "verifier": "v" * 43, "device_name": "Phone"}
_CONTRACTS = Path(__file__).parent / "contracts"
_PUBLIC = yaml.safe_load((_CONTRACTS / "app-integration.yaml").read_text())
_REMOTE = yaml.safe_load((_CONTRACTS / "account-service.yaml").read_text())


def schema_check(contract, schema, payload):
    Draft202012Validator(
        {"$ref": "#/$defs/data", "$defs": {"data": schema}, "components": contract["components"]},
        format_checker=FormatChecker(),
    ).validate(payload)


def response_check(response, template=None):
    route = _PUBLIC["paths"][template or response.request.url.path][response.request.method.lower()]
    schema = route["responses"][str(response.status_code)].get("content")
    if schema is not None:
        schema_check(_PUBLIC, schema["application/json"]["schema"], response.json())
    else:
        assert response.content == b""


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


class Clock:
    now = _CLOCK_START

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now += timedelta(**kwargs)


def identity(*, account_id=1, version=1, name="Lin", locale="en", **fields):
    return {
        "service_id": SERVICE_ID, "kind": "login", "account_id": subject(account_id),
        "session_version": version, "display_name": name, "locale": locale, **fields,
    }


def active(account_id, version):
    return {"account_id": subject(account_id), "state": "active", "session_version": version}


class Upstream:
    def __init__(self):
        self.calls = []
        self.statuses = {}
        self.reply = None

    async def __call__(self, request):
        path = request.url.path
        self.calls.append(request)
        assert "cookie" not in request.headers
        if request.method == "POST":
            assert request.headers["authorization"] == "Bearer " + ACCOUNT_KEY
            body = json.loads(request.content)
            schema = _REMOTE["paths"][path]["post"]["requestBody"]["content"]["application/json"]["schema"]
            schema_check(_REMOTE, schema, body)
        else:
            body = None
            assert "authorization" not in request.headers
        if self.reply is not None:
            response = self.reply(request, body)
            if asyncio.iscoroutine(response):
                response = await response
            if response is not None:
                return response
        if path == _REDEEM:
            return httpx.Response(200, json=identity())
        if path == _STATUS:
            return httpx.Response(200, json={
                "service_id": SERVICE_ID,
                "accounts": [
                    self.statuses.get(value, {"account_id": value, "state": "unknown"})
                    for value in body["account_ids"]
                ],
            })
        assert path == "/v1/config"
        return httpx.Response(200, json={
            "service_id": SERVICE_ID, "email_verification": True, "client_iterations": 600000,
        })


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def upstream():
    return Upstream()


@pytest.fixture
def local_api(migrated_database, clock, upstream):
    app = create_app(engine=migrated_database, clock=clock, transport=httpx.MockTransport(upstream), run_jobs=False)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def login(client, **changes):
    result = client.post(_LOGIN, json=_BODY | changes)
    response_check(result)
    return result


def run_on_app(client, func, *args):
    return client.portal.call(func, *args)


def change_hint(client, account=1, key=NOTIFY_KEYS[0]):
    response = client.post(_NOTIFY, headers=bearer(key), json={"account_id": subject(account)})
    response_check(response)
    return response


def test_config_login_profile_and_device_lifecycle(local_api, migrated_database, upstream, clock):
    response = local_api.get(_CONFIG)
    assert response.json() == {"account_service_url": "https://account.test", "service_id": SERVICE_ID}
    response_check(response)
    first = login(local_api)
    assert first.status_code == 201
    result = first.json()
    original = result["token"]
    assert data(migrated_database, AccountSession)[0].token_hash == token_hash(original)
    assert len(data(migrated_database, Space)) == len(data(migrated_database, Member)) == 1
    assert local_api.app.state.account_sync._queue.qsize() == 1

    headers = bearer(original) | {"Idempotency-Key": str(uuid4())}
    for _ in range(2):
        patch = local_api.patch("/api/account", headers=headers, json={"display_name": "Local", "ui_locale": "zh-CN"})
        response_check(patch)
        assert patch.json()["display_name"] == "Local"
    for patch_headers, patch_body in ((bearer(original), {"display_name": "x"}), (headers, {})):
        response = local_api.patch("/api/account", headers=patch_headers, json=patch_body)
        error(response, 422, "validation_error")
        response_check(response)
    assert not data(migrated_database, WriteReceipt)

    upstream.reply = lambda _request, _body: httpx.Response(200, json=identity(name="Remote", locale="en"))
    second = login(local_api, device_name="Laptop").json()
    assert second["account"] == {"id": result["account"]["id"], "account_id": subject(1),
                                 "display_name": "Local", "ui_locale": "zh-CN"}
    assert len(data(migrated_database, Space)) == 1
    assert local_api.app.state.account_sync._queue.qsize() == 1
    profile = local_api.get("/api/account", headers=bearer(second["token"]))
    assert profile.json() == second["account"]
    response_check(profile)

    devices = local_api.get("/api/auth/sessions", headers=bearer(original))
    response_check(devices)
    assert {row["device_name"]: row["current"] for row in devices.json()} == {"Phone": True, "Laptop": False}
    upstream.reply = lambda _request, _body: httpx.Response(200, json=identity(account_id=2))
    third = login(local_api).json()
    foreign_id = next(row.id for row in data(migrated_database, AccountSession)
                      if row.token_hash == token_hash(third["token"]))
    for session_id in (foreign_id, 8642):
        revoked = local_api.delete(f"/api/auth/sessions/{session_id}", headers=bearer(original))
        assert revoked.status_code == 204
        response_check(revoked, "/api/auth/sessions/{session_id}")
    assert local_api.get("/api/account", headers=bearer(third["token"])).status_code == 200
    assert local_api.post("/api/auth/sessions/revoke-others", headers=bearer(original)).status_code == 204
    error(local_api.get("/api/account", headers=bearer(second["token"])), 401, "session_invalid")
    assert local_api.delete(_LOGIN, headers=bearer(original)).status_code == 204
    error(local_api.get("/api/account", headers=bearer(original)), 401, "session_invalid")
    assert len(upstream.calls) == 3


def test_session_refresh_cutoffs_without_upstream_access(local_api, migrated_database, clock, upstream):
    token = login(local_api).json()["token"]
    headers = bearer(token)
    clock.advance(minutes=59)
    assert local_api.get("/api/spaces", headers=headers).status_code == 200
    assert data(migrated_database, AccountSession)[0].last_used_at == _CLOCK_START
    clock.advance(minutes=1)
    assert local_api.get("/api/spaces", headers=headers).status_code == 200
    assert data(migrated_database, AccountSession)[0].last_used_at == clock.now
    clock.advance(days=30)
    error(local_api.get("/api/spaces", headers=headers), 401, "session_invalid")
    assert len(upstream.calls) == 1


@pytest.mark.parametrize("authorization", [None, "Basic abc", "Bearer invalid", "Bearer " + "x" * 43])
def test_malformed_and_unknown_tokens_are_local_failures(local_api, upstream, authorization):
    headers = {"Authorization": authorization} if authorization else {}
    error(local_api.get("/api/account", headers=headers), 401, "session_invalid")
    assert not upstream.calls


@pytest.mark.parametrize("payload", [{}, _BODY | {"extra": "not sent"}, _BODY | {"verifier": "+" * 43}, _BODY | {"device_name": ""}])
def test_login_validates_before_exchange(local_api, upstream, payload):
    response = local_api.post(_LOGIN, json=payload)
    error(response, 422, "validation_error")
    response_check(response)
    assert not upstream.calls


@pytest.mark.parametrize("fault", ["expired", "429", "500", "401", "redirect", "invalid", "kind", "version", "wrong-id"])
def test_login_maps_upstream_failures(local_api, migrated_database, upstream, caplog, fault):
    secret = subject(1)
    responses = {
        "expired": lambda: httpx.Response(403, json={"code": "grant_invalid"}),
        "429": lambda: httpx.Response(429),
        "500": lambda: httpx.Response(500, text=secret),
        "401": lambda: httpx.Response(401),
        "redirect": lambda: httpx.Response(302, headers={"Location": "https://bad.test"}),
        "invalid": lambda: httpx.Response(200, text=secret),
        "kind": lambda: httpx.Response(200, json=identity(kind="confirmation")),
        "version": lambda: httpx.Response(200, json=identity(version=True)),
        "wrong-id": lambda: httpx.Response(200, json=identity(service_id=subject(3))),
    }
    upstream.reply = lambda *_: responses[fault]()
    response = login(local_api)
    if fault == "expired":
        error(response, 401, "login_code_invalid")
    else:
        error(response, 503, "account_service_unavailable")
    assert len(upstream.calls) == 1
    assert not data(migrated_database, Account)
    assert secret not in caplog.text and secret not in response.text


@pytest.mark.parametrize("exception", [httpx.ReadTimeout, httpx.RemoteProtocolError])
@pytest.mark.parametrize("recover", [True, False])
def test_exchange_retries_same_redemption_id_without_database_connection(
    local_api, migrated_database, upstream, exception, recover,
):
    requests = []
    checked = set()

    def checkout(_connection, record, _proxy):
        checked.add(record)

    def checkin(_connection, record):
        checked.discard(record)

    def transient(req, body):
        assert not checked
        requests.append(body)
        if len(requests) == 1 or not recover:
            raise exception("Private token value", request=req)

    event.listen(migrated_database, "checkout", checkout)
    event.listen(migrated_database, "checkin", checkin)
    upstream.reply = transient
    try:
        assert login(local_api).status_code == (201 if recover else 503)
        assert len(requests) == 2 and requests[0] == requests[1]
    finally:
        event.remove(migrated_database, "checkout", checkout)
        event.remove(migrated_database, "checkin", checkin)


@pytest.mark.parametrize("local_status", ["stale", "deleted", "tombstone"])
def test_login_cannot_reactivate_deleted_or_stale_subject(local_api, migrated_database, local_status):
    with migrated_database.begin() as connection:
        if local_status == "tombstone":
            connection.execute(DeletedSubject.__table__.insert().values(subject=subject(1), deleted_at=_CLOCK_START))
        else:
            seed_account(connection, 1, state="deleted" if local_status == "deleted" else "active", session_version=2)
    error(login(local_api), 401, "login_code_invalid")
    assert not data(migrated_database, AccountSession)
    assert not data(migrated_database, Space)


@pytest.mark.parametrize("placeholder", [False, True])
@pytest.mark.parametrize("change", ["upgrade", "delete", "failed-hint"])
def test_first_activation_rechecks_change_arriving_before_commit(
    local_api, migrated_database, upstream, clock, placeholder, change,
):
    if placeholder:
        with migrated_database.begin() as connection:
            seed_account(connection, 1)
    reached, resume = Event(), Event()

    async def respond(_request, body):
        if body.get("kind") == "login":
            reached.set()
            assert await asyncio.to_thread(resume.wait, 10)
            return httpx.Response(200, json=identity())
        if change == "failed-hint":
            return httpx.Response(500)

    upstream.reply = respond
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(login, local_api)
        try:
            assert reached.wait(10)
            upstream.statuses[subject(1)] = (active(1, 2) if change != "delete"
                                               else {"account_id": subject(1), "state": "deleted"})
            assert change_hint(local_api).status_code == 202
            assert len(upstream.calls) == 1
            assert local_api.app.state.account_sync._queue.qsize() == int(placeholder)
        finally:
            resume.set()
        token = pending.result().json()["token"]
    sync = local_api.app.state.account_sync
    assert sync._queue.qsize() == 1
    run_on_app(local_api, sync.process_hint)
    if change == "failed-hint":
        assert local_api.get("/api/account", headers=bearer(token)).status_code == 200
        clock.advance(seconds=60)
        upstream.reply = None
        run_on_app(local_api, sync.poll_once)
    else:
        assert clock() == _CLOCK_START
    error(local_api.get("/api/account", headers=bearer(token)), 401, "session_invalid")
    account, = data(migrated_database, Account)
    assert account.state == ("deleted" if change == "delete" else "active")
    assert (account.session_version, account.display_name) == (1 if change == "delete" else 2, "Lin")


def test_twenty_concurrent_first_logins_create_one_account_and_personal_space(
    local_api, migrated_database, upstream,
):
    deadlocks = []

    def capture(context):
        if context.original_exception.args[:1] == (1213,):
            deadlocks.append(context.statement)

    event.listen(migrated_database, "handle_error", capture)
    try:
        with ThreadPoolExecutor(max_workers=20) as executor:
            results = list(executor.map(lambda n: login(local_api, device_name=f"Device {n}"), range(20)))
    finally:
        event.remove(migrated_database, "handle_error", capture)
    assert not deadlocks
    assert [item.status_code for item in results] == [201] * 20
    assert len({item.json()["token"] for item in results}) == 20
    assert len(data(migrated_database, Account)) == len(data(migrated_database, Space)) == 1
    assert len(data(migrated_database, AccountSession)) == 20
    assert len(upstream.calls) == 20


def test_local_sessions_survive_account_service_outage_and_app_restart(local_api, migrated_database, upstream, clock):
    token = login(local_api).json()["token"]
    upstream.reply = lambda *_: httpx.Response(503)
    app = create_app(engine=migrated_database, clock=clock, transport=httpx.MockTransport(upstream))
    with TestClient(app, raise_server_exceptions=False) as restarted:
        assert restarted.get("/api/spaces", headers=bearer(token)).status_code == 200
        write = restarted.post("/api/spaces", headers=bearer(token) | {"Idempotency-Key": str(uuid4())},
                               json={"name": "Offline home"})
        assert write.status_code == 201, write.text
        error(login(restarted), 503, "account_service_unavailable")


def test_notification_checks_keys_before_parsing_body(local_api, upstream):
    bad = local_api.post(_NOTIFY, headers=bearer("x" * 33), content=b"{")
    error(bad, 401, "service_key_invalid")
    response_check(bad)
    for key in NOTIFY_KEYS:
        assert change_hint(local_api, account=33, key=key).status_code == 202
    body = local_api.post(_NOTIFY, headers=bearer(NOTIFY_KEYS[0]), json={"account_id": "invalid"})
    error(body, 422, "validation_error")
    response_check(body)
    assert not upstream.calls


@pytest.mark.parametrize("change,name", [
    ({"ACCOUNT_SERVICE_URL": "https://user:private@example.test/"}, "ACCOUNT_SERVICE_URL"),
    ({"ACCOUNT_SERVICE_URL": "http://private.test:99999/"}, "ACCOUNT_SERVICE_URL"),
    ({"ACCOUNT_SERVICE_ID": "private-id"}, "ACCOUNT_SERVICE_ID"),
    ({"ACCOUNT_SERVICE_KEY": "private-short"}, "ACCOUNT_SERVICE_KEY"),
    ({"ACCOUNT_NOTIFY_KEYS": "one,two,private"}, "ACCOUNT_NOTIFY_KEYS"),
    ({"STOCK_MANAGER_SERVICE_KEY": ""}, "STOCK_MANAGER_URL"),
    ({"STOCK_MANAGER_SERVICE_KEY": ACCOUNT_KEY}, "distinct"),
    ({"INVITE_CODE_SECRET": "private-short"}, "INVITE_CODE_SECRET"),
])
def test_invalid_config_aborts_without_startup_connection(monkeypatch, migrated_database, change, name):
    for key, value in change.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(RuntimeError, match=name) as failure:
        with TestClient(create_app(engine=migrated_database, run_jobs=False)):
            pytest.fail("Invalid settings started")
    assert "private" not in str(failure.value)


def test_admin_exports_both_pending_and_purged_deletions(migrated_database, monkeypatch, capsys):
    import sys

    from pet_manager import admin

    with migrated_database.begin() as connection:
        seed_account(connection, 1, state="deleted")
        seed_account(connection, 2)
        connection.execute(DeletedSubject.__table__.insert().values(subject=subject(3), deleted_at=_CLOCK_START))
    monkeypatch.setattr(sys, "argv", ["pet_manager.admin", "deleted-subjects"])
    monkeypatch.setenv("DATABASE_URL", migrated_database.url.render_as_string(hide_password=False))
    admin.main()
    assert capsys.readouterr().out.splitlines() == [subject(1), subject(3)]


def test_disabling_stock_imports_requires_no_connection(monkeypatch, migrated_database, clock, upstream):
    monkeypatch.delenv("STOCK_MANAGER_URL")
    monkeypatch.delenv("STOCK_MANAGER_SERVICE_KEY")
    app = create_app(engine=migrated_database, clock=clock, transport=httpx.MockTransport(upstream), run_jobs=False)
    with TestClient(app) as api:
        token = login(api).json()["token"]
        headers = bearer(token) | {"Idempotency-Key": str(uuid4())}
        candidates = api.get("/api/spaces/import-candidates", headers=headers)
        assert candidates.status_code == 200 and candidates.json() == []
        imported = api.post("/api/spaces/import", json={"source_space_ids": [45]}, headers=headers)
        assert imported.status_code == 200 and imported.json()["results"][0]["status"] == "not_found"
    assert len(upstream.calls) == 1 and upstream.calls[0].url.path == _REDEEM


def test_removal_rechecks_permission_after_network_exchange(local_api, migrated_database, upstream):
    from sqlalchemy import update

    from test_spaces import join

    logged = login(local_api).json()
    sender = logged["account"]["id"]
    headers = bearer(logged["token"]) | {"Idempotency-Key": str(uuid4())}
    home = local_api.post("/api/spaces", json={"name": "Home"}, headers=headers).json()["id"]
    target = join(migrated_database, home, 2, "New member")
    resource = {"space_id": home, "member_id": target}
    upstream.reply = lambda *_: None

    def revoke(_request, body):
        assert body["redemption_id"] == key
        with migrated_database.begin() as connection:
            connection.execute(update(Space).where(Space.id == home).values(remover_account_id=2))
        return httpx.Response(200, json={
            "service_id": SERVICE_ID, "kind": "confirmation", "account_id": subject(sender),
            "session_version": 1, "action": "space.remove_member", "resource": resource,
        })

    upstream.reply = revoke
    key = str(uuid4())
    path = f"/api/spaces/{home}/members/{target}"
    headers.update({"X-Action-Confirmation": "a" * 43, "Idempotency-Key": key})
    error(local_api.delete(path, headers=headers), 403, "removal_not_allowed")
    assert data(migrated_database, Member, Member.id == target)[0].account_id == 2


@pytest.mark.parametrize("mode", ["valid-new-version", "malformed", "unavailable", "expired", "other-resource"])
def test_removal_upstream_errors_and_newer_versions(local_api, migrated_database, upstream, mode):
    from test_spaces import join

    logged = login(local_api).json()
    headers = bearer(logged["token"]) | {"Idempotency-Key": str(uuid4())}
    home = local_api.post("/api/spaces", json={"name": "Home"}, headers=headers).json()["id"]
    member = join(migrated_database, home, 2, "New member")
    path = f"/api/spaces/{home}/members/{member}"
    headers.update({"Idempotency-Key": str(uuid4()), "X-Action-Confirmation": "a" * 43})
    responses = {
        "valid-new-version": httpx.Response(200, json={
            "service_id": SERVICE_ID, "kind": "confirmation", "account_id": subject(1),
            "session_version": 2, "action": "space.remove_member", "resource": {"space_id": home, "member_id": member},
        }),
        "malformed": httpx.Response(200, json={"kind": "confirmation"}),
        "unavailable": httpx.Response(500),
        "expired": httpx.Response(403, json={"code": "grant_invalid"}),
        "other-resource": httpx.Response(200, json={
            "service_id": SERVICE_ID, "kind": "confirmation", "account_id": subject(1),
            "session_version": 1, "action": "space.remove_member", "resource": {"space_id": home, "member_id": member + 1},
        }),
    }
    upstream.reply = lambda *_: responses[mode]
    response = local_api.delete(path, headers=headers)
    if mode == "valid-new-version":
        error(response, 401, "session_invalid")
        assert data(migrated_database, Account)[0].session_version == 2
    elif mode in ("unavailable", "malformed"):
        error(response, 503, "account_service_unavailable")
    else:
        error(response, 403, "confirmation_invalid")
    assert data(migrated_database, Member, Member.id == member)[0].account_id == 2
