"""Account synchronization and deletion scheduling through the new contract."""

import asyncio
from datetime import datetime, timedelta

import httpx
import pytest

from conftest import SERVICE_ID, seed_account, subject
from pet_manager.api import account_sync
from pet_manager.api.models import Account, AccountSession, DeletedSubject, Member, Space
from test_auth import active, bearer, change_hint, clock as clock, local_api as local_api
from test_auth import login, response_check, run_on_app, upstream as upstream
from test_spaces import data, error


def test_empty_sync_probes_public_config_and_health_expires(local_api, clock, upstream):
    sync = local_api.app.state.account_sync
    assert local_api.get("/api/health/account-sync").status_code == 200
    run_on_app(local_api, sync.poll_once)
    assert upstream.calls[0].url.path == "/v1/config"
    assert sync.last_success == clock()
    clock.advance(minutes=10)
    response = local_api.get("/api/health/account-sync")
    assert response.status_code == 200
    response_check(response)
    clock.advance(microseconds=1)
    response = local_api.get("/api/health/account-sync")
    error(response, 503, "account_sync_stale")
    response_check(response)
    upstream.reply = lambda *_: httpx.Response(200, json={
        "service_id": subject(1), "client_iterations": 600000, "email_verification": False,
    })
    run_on_app(local_api, sync.poll_once)
    assert not sync.healthy()
    upstream.reply = None
    run_on_app(local_api, sync.poll_once)
    assert sync.healthy()


@pytest.mark.parametrize("fault", ["unknown", "empty", "duplicate", "extra", "500", "disconnect", "wrong", "bad"])
def test_unusable_status_never_revokes_or_erases(
    local_api, migrated_database, upstream, clock, caplog, fault,
):
    token = login(local_api).json()["token"]
    sync = local_api.app.state.account_sync
    deleted = {"account_id": subject(1), "state": "deleted"}

    def response(request, _body):
        if fault == "disconnect":
            raise httpx.ReadError(subject(1), request=request)
        if fault == "500":
            return httpx.Response(500)
        entries = {
            "unknown": [{"account_id": subject(1), "state": "unknown"}], "empty": [],
            "duplicate": [deleted, deleted], "extra": [deleted, active(3, 2)], "wrong": [deleted],
            "bad": [active(1, True)],
        }[fault]
        return httpx.Response(200, json={
            "service_id": subject(77) if fault == "wrong" else SERVICE_ID, "accounts": entries,
        })

    upstream.reply = response
    run_on_app(local_api, sync.poll_once)
    account, = data(migrated_database, Account)
    assert account.state == "active" and account.session_version == 1
    assert len(data(migrated_database, Space)) == len(data(migrated_database, Member)) == 1
    assert len(data(migrated_database, AccountSession)) == 1
    assert local_api.get("/api/account", headers=bearer(token)).status_code == 200
    assert sync.last_success == (clock() if fault == "unknown" else None)
    assert subject(1) not in caplog.text


def test_sync_never_regresses_version_or_reactivates_deleted_account(
    local_api, migrated_database, upstream, clock, caplog,
):
    token = login(local_api).json()["token"]
    sync = local_api.app.state.account_sync
    upstream.statuses[subject(1)] = active(1, 2)
    run_on_app(local_api, sync.poll_once)
    error(local_api.get("/api/account", headers=bearer(token)), 401, "session_invalid")
    upstream.statuses[subject(1)] = active(1, 1)
    run_on_app(local_api, sync.poll_once)
    assert "regressed twice" not in caplog.text
    run_on_app(local_api, sync.poll_once)
    assert "regressed twice for local account 1" in caplog.text
    assert data(migrated_database, Account)[0].session_version == 2

    upstream.statuses[subject(1)] = {"account_id": subject(1), "state": "deleted"}
    run_on_app(local_api, sync.poll_once)
    first = clock()
    assert data(migrated_database, Account)[0].deleted_seen_at == first
    clock.advance(hours=19)
    run_on_app(local_api, sync.poll_once)
    assert data(migrated_database, Account)[0].deleted_seen_at == first
    upstream.statuses[subject(1)] = active(1, 2)
    run_on_app(local_api, sync.poll_once)
    row, = data(migrated_database, Account)
    assert row.state == "deleted" and row.deleted_seen_at is None
    assert "returned active for deleted local account 1" in caplog.text
    upstream.statuses[subject(1)] = {"account_id": subject(1), "state": "deleted"}
    run_on_app(local_api, sync.poll_once)
    assert data(migrated_database, Account)[0].deleted_seen_at == clock()
    assert subject(1) not in caplog.text


def test_status_batches_limit_and_freshness_requires_every_batch(
    local_api, migrated_database, upstream, clock,
):
    with migrated_database.begin() as connection:
        for account_id in range(1, 502):
            seed_account(connection, account_id)
    batches = []

    def respond(_request, body):
        batches.append(body["account_ids"])
        if len(body["account_ids"]) != 500:
            return httpx.Response(500)
        return httpx.Response(200, json={
            "service_id": SERVICE_ID,
            "accounts": [{"account_id": value, "state": "unknown"} for value in body["account_ids"]],
        })

    upstream.reply = respond
    sync = local_api.app.state.account_sync
    run_on_app(local_api, sync.poll_once)
    assert [len(chunk) for chunk in batches] == [500, 1]
    assert sync.last_success is None


def test_hint_queue_deduplicates_and_is_bounded(local_api, migrated_database, caplog):
    with migrated_database.begin() as connection:
        seed_account(connection, 1)
        seed_account(connection, 2)
    sync = local_api.app.state.account_sync
    sync._queue = asyncio.Queue(maxsize=1)
    assert change_hint(local_api, 1).status_code == 202
    assert change_hint(local_api, 1).status_code == 202
    assert "queue is full" not in caplog.text
    assert change_hint(local_api, 2).status_code == 202
    assert sync._queue.qsize() == 1 and "queue is full" in caplog.text
    run_on_app(local_api, sync.process_hint)
    assert sync._queue.empty()


@pytest.mark.parametrize("fault", ["unknown", "active", "failure", "young", "guardrail", "second-batch", "deleted"])
def test_cleanup_requires_explicit_fresh_deletion_and_age(
    local_api, migrated_database, upstream, clock, monkeypatch, fault,
):
    amount = 4 if fault == "guardrail" else 2 if fault == "second-batch" else 1
    with migrated_database.begin() as connection:
        for number in range(1, amount + 1):
            seed_account(connection, number, state="deleted",
                         deleted_seen_at=clock() - timedelta(hours=19 if fault == "young" else 21))

    def respond(_request, body):
        if fault == "failure" or (fault == "second-batch" and body["account_ids"] == [subject(2)]):
            return httpx.Response(500)
        statuses = [
            active(1, 1) if fault == "active" else
            {"account_id": value, "state": "unknown" if fault == "unknown" else "deleted"}
            for value in body["account_ids"]
        ]
        return httpx.Response(200, json={"service_id": SERVICE_ID, "accounts": statuses})

    monkeypatch.setattr(account_sync, "BATCH_SIZE", 1)
    upstream.reply = respond
    run_on_app(local_api, local_api.app.state.account_sync.cleanup_once)
    if fault == "deleted":
        assert not data(migrated_database, Account)
        assert [row.subject for row in data(migrated_database, DeletedSubject)] == [subject(1)]
    else:
        assert len(data(migrated_database, Account)) == amount
        assert not data(migrated_database, DeletedSubject)
    if fault == "active":
        assert data(migrated_database, Account)[0].deleted_seen_at is None
    if fault == "young":
        assert not upstream.calls


def test_cleanup_and_poll_schedulers_run_without_real_delays(migrated_database, clock, upstream, monkeypatch, caplog):
    async def run():
        sync = account_sync.AccountSync(migrated_database, upstream, clock)
        stop = asyncio.Event()
        delays = []
        calls = []

        async def elapsed(waitable, *, timeout):
            waitable.close()
            delays.append(timeout)
            clock.advance(seconds=timeout)
            raise TimeoutError

        async def poll():
            calls.append("poll")
            if calls.count("poll") == 2:
                stop.set()

        async def cleanup():
            calls.append("cleanup")
            if calls.count("cleanup") == 1:
                raise RuntimeError("private")
            stop.set()

        monkeypatch.setattr(account_sync.asyncio, "wait_for", elapsed)
        monkeypatch.setattr(sync, "poll_once", poll)
        monkeypatch.setattr(sync, "cleanup_once", cleanup)
        await sync.poll_forever(stop)
        stop.clear()
        clock.now = datetime(2026, 1, 1, 19)
        await sync.cleanup_forever(stop)
        assert delays == [60, 60, 0, 86400]
        assert calls == ["poll", "poll", "cleanup", "cleanup"]

    asyncio.run(run())
    assert "Nightly account cleanup failed: RuntimeError" in caplog.text


@pytest.mark.parametrize("loop", ["poll_forever", "hints_forever", "cleanup_forever"])
@pytest.mark.parametrize("turns", range(10))
def test_shutdown_racing_with_account_status_response(migrated_database, clock, monkeypatch, loop, turns):
    from conftest import NOTIFY_KEYS
    from pet_manager.api.main import create_app

    async def dormant(self, stop=None):
        await (stop if stop is not None else asyncio.Event()).wait()

    for name in ("poll_forever", "hints_forever", "cleanup_forever"):
        if name != loop:
            monkeypatch.setattr(account_sync.AccountSync, name, dormant)

    clock.now = datetime(2026, 8, 8, 19)
    with migrated_database.begin() as connection:
        if loop == "cleanup_forever":
            seed_account(connection, 1, state="deleted", deleted_seen_at=clock() - timedelta(days=1))
        else:
            seed_account(connection, 1)

    async def run():
        request_sent, release_response, response_sent = (asyncio.Event() for _ in range(3))

        async def respond(request):
            assert request.url.path == "/internal/v1/accounts/status"
            request_sent.set()
            await release_response.wait()
            entry = {"account_id": subject(1), "state": "deleted"} if loop == "cleanup_forever" else active(1, 2)
            response = httpx.Response(200, json={"service_id": SERVICE_ID, "accounts": [entry]})
            response_sent.set()
            return response

        app = create_app(engine=migrated_database, clock=clock, transport=httpx.MockTransport(respond))
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        try:
            async with asyncio.timeout(2):
                if loop == "hints_forever":
                    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://local.test") as api:
                        hint = await api.post("/api/internal/account-changed", headers=bearer(NOTIFY_KEYS[0]),
                                              json={"account_id": subject(1)})
                    assert hint.status_code == 202
                await request_sent.wait()
                release_response.set()
                await response_sent.wait()
                for _ in range(turns):
                    await asyncio.sleep(0)
        finally:
            release_response.set()
            async with asyncio.timeout(2):
                await lifespan.__aexit__(None, None, None)

    asyncio.run(run())
