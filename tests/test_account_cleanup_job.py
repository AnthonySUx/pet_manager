import asyncio
import json
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, insert, select

from pet_manager.api import account_cleanup_job as job, main
from pet_manager.api.auth import AccountService, stock_manager_account_url
from pet_manager.api.models import Base, MissingAccount, Space

_NOW = datetime(2026, 12, 27, 19)
_KEY = b"k" * 36
_ENDPOINT = httpx.URL("https://stock.test/internal%2Fprefix/api/account")


def _seed(engine, count, *, waiting=True):
    with engine.begin() as connection:
        if count:
            connection.execute(insert(Space), [
                {"id": number, "kind": "personal", "name": "Private", "created_by_account_id": number}
                for number in range(1, count + 1)
            ])
        if waiting:
            connection.execute(insert(MissingAccount), [
                {"account_id": 1, "first_missing_at": _NOW - timedelta(days=1)},
                {"account_id": 9001, "first_missing_at": _NOW - timedelta(days=3)},
            ])


def _snapshot(engine):
    with engine.connect() as connection:
        return {
            table.name: connection.execute(select(table).order_by(*table.primary_key.columns)).all()
            for table in Base.metadata.sorted_tables
        }


def _waiting(engine):
    with engine.connect() as connection:
        return dict(connection.execute(select(MissingAccount.account_id, MissingAccount.first_missing_at)).all())


async def _run(engine, respond, *, stop=None):
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond), trust_env=False) as client:
        await job.run_account_cleanup(
            engine, AccountService(client, _ENDPOINT), _KEY, _NOW, stop or asyncio.Event(),
        )


@pytest.mark.parametrize("fault", [
    301, 307, 401, 404, 422, 500, 503, "timeout", "disconnect", "bad_json", "not_object",
    "missing_field", "not_array", "bool", "string", "float", "repeated", "unrequested",
    "duplicate_field", "nan",
])
def test_invalid_account_check_never_changes_data(migrated_database, caplog, fault):
    _seed(migrated_database, 5)
    before = _snapshot(migrated_database)
    payload = {
        "bad_json": b'{"existing":[2,3,4,5]',
        "not_object": b'[2,3,4,5]',
        "missing_field": b'{}',
        "not_array": b'{"existing":{}}',
        "bool": b'{"existing":[true,2,3,4,5]}',
        "string": b'{"existing":["2",3,4,5]}',
        "float": b'{"existing":[2.0,3,4,5]}',
        "repeated": b'{"existing":[2,2,3,4,5]}',
        "unrequested": b'{"existing":[2,3,4,5,91827]}',
        "duplicate_field": b'{"existing":[1,2,3,4,5],"existing":[2,3,4,5]}',
        "nan": b'{"existing":[2,3,4,5],"ignored":NaN}',
    }
    calls = []

    def respond(request):
        calls.append(request)
        diagnostic = f"{_KEY.decode()} 91827 Private"
        if isinstance(fault, int):
            return httpx.Response(fault, text=diagnostic, headers={"Location": "/wrong-endpoint"})
        if fault == "timeout":
            raise httpx.ReadTimeout(diagnostic, request=request)
        if fault == "disconnect":
            raise httpx.ConnectError(diagnostic, request=request)
        return httpx.Response(200, content=payload[fault])

    asyncio.run(_run(migrated_database, respond))
    assert len(calls) == 1
    assert _snapshot(migrated_database) == before
    assert "check discarded" in caplog.text
    assert _KEY.decode() not in caplog.text and "91827" not in caplog.text and "Private" not in caplog.text


@pytest.mark.parametrize("fault_second_batch", [False, True])
def test_account_check_batches_and_releases_database(migrated_database, fault_second_batch, monkeypatch):
    _seed(migrated_database, 501)
    before = _snapshot(migrated_database)
    expected = (
        [list(range(1, 501)), [501]],
        {1: _NOW - timedelta(days=1), 501: _NOW},
    )
    requests = []
    checked_out = set()

    def checkout(connection, _record, _proxy):
        checked_out.add(id(connection))

    def checkin(connection, _record):
        checked_out.remove(id(connection))

    def respond(request):
        assert request.method == "POST"
        assert request.url.raw_path == b"/internal%2Fprefix/api/internal/accounts/exists"
        assert request.headers["Authorization"].encode() == b"Bearer " + _KEY
        assert not checked_out
        ids = json.loads(request.content)["account_ids"]
        requests.append(ids)
        if fault_second_batch and len(requests) == 2:
            return httpx.Response(503)
        found = json.dumps([value for value in ids if value not in (1, 501)])
        return httpx.Response(200, content=f'{{"existing":{found},"future":{{"existing":0,"existing":1}}}}')

    async def no_delete(_engine, ids, _now, _stop):
        assert ids == [1]

    monkeypatch.setattr(job, "clean_confirmed", no_delete)
    event.listen(migrated_database, "checkout", checkout)
    event.listen(migrated_database, "checkin", checkin)
    try:
        asyncio.run(_run(migrated_database, respond))
    finally:
        event.remove(migrated_database, "checkout", checkout)
        event.remove(migrated_database, "checkin", checkin)
    assert requests == expected[0]
    if fault_second_batch:
        assert _snapshot(migrated_database) == before
    else:
        assert _waiting(migrated_database) == expected[1]


@pytest.mark.parametrize(("total", "missing", "blocked"), [
    (3, 3, True), (4, 3, False), (20, 4, False), (19, 4, True), (20, 5, True),
])
def test_account_cleanup_safety_limits(migrated_database, caplog, total, missing, blocked):
    _seed(migrated_database, total)
    before = _snapshot(migrated_database)
    asyncio.run(_run(migrated_database, lambda _: httpx.Response(
        200, json={"existing": list(range(missing + 1, total + 1))},
    )))
    if blocked:
        assert "safety stop" in caplog.text
        assert _snapshot(migrated_database) == before
    else:
        assert set(_waiting(migrated_database)) == set(range(2, missing + 1))
        with migrated_database.connect() as connection:
            assert connection.scalar(select(Space.id).where(Space.id == 1)) is None


def test_no_account_candidates_prunes_stale_waiting_without_http(migrated_database):
    _seed(migrated_database, 0)
    asyncio.run(_run(migrated_database, lambda _: pytest.fail("Unexpected upstream request")))
    assert not _waiting(migrated_database)


def test_invalid_local_account_is_fail_closed(migrated_database, caplog):
    with migrated_database.begin() as connection:
        connection.execute(insert(Space).values(kind="personal", name="Private", created_by_account_id=0))
    before = _snapshot(migrated_database)
    asyncio.run(_run(migrated_database, lambda _: pytest.fail("Unexpected upstream request")))
    assert _snapshot(migrated_database) == before
    assert "local account IDs are invalid" in caplog.text


def test_stop_during_upstream_cancels_query_without_writes(migrated_database):
    _seed(migrated_database, 2)
    before = _snapshot(migrated_database)

    async def scenario():
        responding = asyncio.Event()
        cancelled = asyncio.Event()
        stop = asyncio.Event()

        async def respond(_request):
            responding.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        task = asyncio.create_task(_run(migrated_database, respond, stop=stop))
        await asyncio.wait_for(responding.wait(), 3)
        stop.set()
        await asyncio.wait_for(task, 3)
        assert cancelled.is_set()
        await _run(migrated_database, lambda _: pytest.fail("Request after shutdown"), stop=stop)

    asyncio.run(scenario())
    assert _snapshot(migrated_database) == before


@pytest.mark.parametrize(("stamp", "expected"), [
    ("2026-12-27T18:59:59.999999", datetime(2026, 12, 27, 19)),
    ("2026-12-27T19:00:00", datetime(2026, 12, 28, 19)),
    ("2026-12-27T20:00:00+01:00", datetime(2026, 12, 28, 19)),
    ("2026-12-31T22:00:00Z", datetime(2027, 1, 1, 19)),
])
def test_next_nightly_run(stamp, expected):
    assert job.next_cleanup_at(datetime.fromisoformat(stamp)) == expected


def test_nightly_waits_and_runs_the_next_day_after_failure(monkeypatch, caplog):
    times = iter((_NOW - timedelta(minutes=10), _NOW, _NOW, _NOW + timedelta(days=1)))
    runs = []
    waits = []

    async def scenario():
        stop = asyncio.Event()

        async def elapsed(awaitable, *, timeout):
            awaitable.close()
            waits.append(timeout)
            raise TimeoutError

        async def run(_engine, _accounts, _key, now, _stop):
            assert len(waits) == len(runs) + 1
            runs.append(now)
            if len(runs) == 1:
                raise ValueError(_KEY.decode())
            stop.set()

        monkeypatch.setattr(job, "utcnow", lambda: next(times))
        monkeypatch.setattr(job.asyncio, "wait_for", elapsed)
        monkeypatch.setattr(job, "run_account_cleanup", run)
        await job.nightly_account_cleanup(object(), object(), _KEY, stop)

    asyncio.run(scenario())
    assert runs == [_NOW, _NOW + timedelta(days=1)]
    assert waits == [600, 86400]
    assert "Nightly account cleanup failed: ValueError" in caplog.text
    assert _KEY.decode() not in caplog.text


def test_stopping_while_waiting_runs_no_cleanup(monkeypatch):
    async def scenario():
        stop = asyncio.Event()
        started = asyncio.Event()
        real_wait = asyncio.wait_for

        async def signal(awaitable, *, timeout):
            started.set()
            return await real_wait(awaitable, timeout)

        monkeypatch.setattr(job.asyncio, "wait_for", signal)
        monkeypatch.setattr(job, "run_account_cleanup", lambda *_: pytest.fail("Unexpected cleanup"))
        waiting = asyncio.create_task(job.nightly_account_cleanup(object(), object(), _KEY, stop))
        await real_wait(started.wait(), 3)
        stop.set()
        await real_wait(waiting, 3)

    asyncio.run(scenario())


@pytest.mark.parametrize("value", [None, "", "   "])
def test_disabled_cleanup_logs_once_and_api_starts(app, monkeypatch, caplog, value):
    if value is not None:
        monkeypatch.setenv("STOCK_MANAGER_SERVICE_KEY", value)
    monkeypatch.setattr(main, "nightly_account_cleanup", lambda *_: pytest.fail("Scheduled without a key"))
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
    assert caplog.text.count("Nightly account cleanup is disabled") == 1


@pytest.mark.parametrize("same", [False, True])
def test_invalid_service_key_rejects_startup_without_echo(app, monkeypatch, same):
    value = "s" * (32 if same else 31)
    monkeypatch.setenv("STOCK_MANAGER_SERVICE_KEY", value)
    monkeypatch.setenv("STOCK_MANAGER_CONFIRMATION_KEY", "s" * 32)
    with pytest.raises(RuntimeError) as failure, TestClient(app):
        pytest.fail("Started with an invalid key")
    assert value not in str(failure.value)
    assert ("different" if same else "32 bytes") in str(failure.value)


def test_configured_cleanup_and_hourly_task_run_independently(app, monkeypatch):
    monkeypatch.setenv("STOCK_MANAGER_SERVICE_KEY", "界" * 11)
    monkeypatch.setenv("STOCK_MANAGER_URL", "https://stock.test/custom/api-base/")
    assert stock_manager_account_url().raw_path == b"/custom/api-base/api/account"

    async def scenario():
        nightly_waiting = asyncio.Event()
        hourly_done = asyncio.Event()
        nightly_done = asyncio.Event()

        async def nightly(_engine, _accounts, key, stop):
            assert key == ("界" * 11).encode("utf-8")
            nightly_waiting.set()
            await stop.wait()
            nightly_done.set()

        async def hourly(_engine, stop):
            await nightly_waiting.wait()
            assert not stop.is_set()
            hourly_done.set()
            await stop.wait()

        monkeypatch.setattr(main, "nightly_account_cleanup", nightly)
        monkeypatch.setattr(main, "_prune_periodically", hourly)
        async with app.router.lifespan_context(app):
            await asyncio.wait_for(hourly_done.wait(), 3)
            assert not nightly_done.is_set()
        assert nightly_done.is_set()

    asyncio.run(scenario())
