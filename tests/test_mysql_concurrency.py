import asyncio
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Lock
from uuid import uuid4

import httpx
import pytest
from alembic import command
from fastapi.testclient import TestClient
from httpx import AsyncClient
from sqlalchemy import event, insert, select

from pet_manager.api import main
from pet_manager.api.models import ActivityLog, HouseholdSettings, Invitation, Member, Space, utcnow

_WORKERS = 8
_ROUNDS = 10
_ACCOUNTS = tuple(range(1, _WORKERS + 1))
_CASES = {
    "first_login": ("GET", 200, "INSERT INTO members"),
    "create_household": ("POST", 201, "INSERT INTO members"),
    "import_distinct": ("POST", 200, "INSERT INTO members"),
    "import_same": ("POST", 200, "INSERT INTO spaces"),
    "import_reverse": ("POST", 200, "INSERT INTO spaces"),
    "mint_code": ("POST", 201, "SELECT spaces.id,"),
    "accept_invite": ("POST", 200, "SELECT spaces.id,"),
}


@pytest.fixture
def mysql_database(database):
    if database.dialect.name != "mysql":
        pytest.skip("requires MySQL")
    return database


def test_mysql_isolation_survives_pool_checkout(mysql_database):
    with mysql_database.connect() as connection:
        original = connection.connection.driver_connection
        first = connection.exec_driver_sql("SELECT @@transaction_isolation").scalar_one()

    with mysql_database.connect() as connection:
        assert connection.connection.driver_connection is original
        second = connection.exec_driver_sql("SELECT @@transaction_isolation").scalar_one()

    assert (first, second) == ("READ-COMMITTED", "READ-COMMITTED")


@pytest.fixture
def mysql_api(mysql_database, migrate, monkeypatch):
    migrate(command.upgrade, "head")
    original_client = httpx.AsyncClient

    def stock(request):
        account_id = int(request.headers["Authorization"].removeprefix("Bearer "))
        name = f"Account {account_id}"
        path = request.url.path
        if path == "/api/account":
            return httpx.Response(200, json={"id": account_id, "display_name": name})
        if path == "/api/spaces":
            return httpx.Response(200, json=[
                {
                    "id": source_id, "kind": "shared", "name": f"Stock {source_id}",
                    "member_id": account_id, "member_count": _WORKERS, "can_remove": False,
                }
                for source_id in range(100, 100 + _ROUNDS * _WORKERS)
            ])
        return httpx.Response(200, json=[{"account_id": account_id, "name": name, "color": "#123456"}])

    monkeypatch.setattr(main.httpx, "AsyncClient", lambda **options: original_client(
        transport=httpx.MockTransport(stock), **options,
    ))
    with TestClient(main.create_app(engine=mysql_database), raise_server_exceptions=False) as client:
        yield client


def _seed_space(connection, space_id, owner, *, kind="shared"):
    connection.execute(insert(Space).values(
        id=space_id, kind=kind, name=f"Household {space_id}", created_by_account_id=owner,
        remover_account_id=owner if kind == "shared" else None,
    ))
    member_id = space_id
    connection.execute(insert(Member).values(
        id=member_id, space_id=space_id, account_id=owner, name=f"Account {owner}", color="#123456", position=0,
    ))
    connection.execute(insert(HouseholdSettings).values(space_id=space_id))
    return member_id


def _round_requests(database, case, round_number):
    if case == "first_login":
        return [(account + round_number * _WORKERS, "/api/spaces", None) for account in _ACCOUNTS]
    if case == "create_household":
        return [(account, "/api/spaces", {"name": f"New {account}"}) for account in _ACCOUNTS]
    if case.startswith("import_"):
        source_id = 100 + round_number * _WORKERS
        sources = {
            "import_distinct": lambda account: [source_id + account - 1],
            "import_same": lambda account: [source_id],
            "import_reverse": lambda account: (
                [source_id, source_id + 1] if account % 2 else [source_id + 1, source_id]
            ),
        }[case]
        return [(account, "/api/spaces/import", {"source_space_ids": sources(account)}) for account in _ACCOUNTS]

    requests = []
    with database.begin() as connection:
        for account in _ACCOUNTS:
            space_id = 1000 + round_number * 2 * _WORKERS + account
            owner = account if case == "mint_code" else account + _WORKERS
            member_id = _seed_space(connection, space_id, owner)
            if case == "mint_code":
                requests.append((account, f"/api/spaces/{space_id}/invites", {"type": "code"}))
            else:
                connection.execute(insert(Invitation).values(
                    id=space_id, space_id=space_id, account_id=account, invited_by_member_id=member_id,
                    name=f"Account {account}", color="#123456",
                ))
                requests.append((account, f"/api/invitations/{space_id}/accept", None))
    return requests


def _assert_round(case, requests, responses):
    if case.startswith("import_"):
        results_by_source = {}
        for (_, _, body), response in zip(requests, responses, strict=True):
            items = response.json()["results"]
            assert [item["source_space_id"] for item in items] == body["source_space_ids"]
            for item in items:
                results_by_source.setdefault(item["source_space_id"], Counter())[item["status"]] += 1
        expected = {"opened": 1} if case == "import_distinct" else {"opened": 1, "already_opened": _WORKERS - 1}
        assert all(statuses == expected for statuses in results_by_source.values())
    elif case == "first_login":
        assert all([entry["kind"] for entry in response.json()] == ["personal"] for response in responses)
        assert len({response.json()[0]["id"] for response in responses}) == _WORKERS
    elif case == "mint_code":
        assert len({response.json()["invites"][0]["code"] for response in responses}) == _WORKERS
    else:
        assert len({response.json()["id"] for response in responses}) == _WORKERS
        assert all(response.json()["member_count"] == (2 if case == "accept_invite" else 1) for response in responses)


@pytest.mark.parametrize("case", _CASES)
def test_mysql_concurrent_writes_without_deadlocks(case, mysql_api, mysql_database):
    method, expected_status, checkpoint = _CASES[case]
    deadlocks = Counter()
    statuses = Counter()
    failures = []
    mutex = Lock()
    barrier = None
    connections = set()

    def count_database_errors(context):
        if context.original_exception.args[:1] == (1213,):
            with mutex:
                deadlocks[(context.statement or "").split(" ", 1)[0]] += 1

    def align_connections(connection, _cursor, statement, _params, _context, _many):
        if barrier is None or not statement.startswith(checkpoint):
            return
        if checkpoint.startswith("SELECT") and "FOR UPDATE" not in statement:
            return
        driver_connection = id(connection.connection.driver_connection)
        with mutex:
            if len(connections) == _WORKERS or driver_connection in connections:
                return
            connections.add(driver_connection)
        # Align actual database connections immediately before the contested statement.
        barrier.wait()

    def send(call):
        account, path, body = call
        return mysql_api.request(method, path, json=body, headers={
            "Authorization": f"Bearer {account:043d}", "Idempotency-Key": str(uuid4()),
        })

    if case != "first_login":
        with mysql_database.begin() as connection:
            for account in _ACCOUNTS:
                _seed_space(connection, account, account, kind="personal")
    event.listen(mysql_database, "handle_error", count_database_errors)
    event.listen(mysql_database, "before_cursor_execute", align_connections)
    try:
        with ThreadPoolExecutor(max_workers=_WORKERS) as workers:
            for round_number in range(_ROUNDS):
                requests = _round_requests(mysql_database, case, round_number)
                barrier = Barrier(_WORKERS, timeout=4)
                connections.clear()
                responses = list(workers.map(send, requests))
                barrier = None
                assert len(connections) == _WORKERS
                statuses.update(response.status_code for response in responses)
                if all(response.status_code == expected_status for response in responses):
                    try:
                        _assert_round(case, requests, responses)
                    except AssertionError as exc:
                        failures.append((round_number + 1, str(exc)))
    finally:
        event.remove(mysql_database, "before_cursor_execute", align_connections)
        event.remove(mysql_database, "handle_error", count_database_errors)

    print(f"{case}: 1213={sum(deadlocks.values())}, statements={dict(deadlocks)}, HTTP={dict(statuses)}")
    assert not deadlocks, deadlocks
    assert statuses == {expected_status: _ROUNDS * _WORKERS}
    assert not failures, failures


_SHARED_SPACE = 1000


def _seed_household_accounts(database):
    with database.begin() as connection:
        for account in _ACCOUNTS:
            _seed_space(connection, account, account, kind="personal")
        _seed_space(connection, _SHARED_SPACE, _ACCOUNTS[0])
        connection.execute(insert(Member), [
            {
                "space_id": _SHARED_SPACE, "account_id": account, "name": f"Account {account}",
                "color": "#123456", "position": position,
            }
            for position, account in enumerate(_ACCOUNTS[1:], 1)
        ])


def _race_space_lock(database, operations, *, space_id=None):
    workers = len(operations)
    barrier = Barrier(workers, timeout=10)
    mutex = Lock()
    connections = set()
    deadlocks = []

    def align(connection, _cursor, statement, parameters, _context, _many):
        if not statement.startswith("SELECT spaces.id,") or "FOR UPDATE" not in statement:
            return
        values = parameters.values() if isinstance(parameters, dict) else parameters
        if space_id is not None and space_id not in values:
            return
        with mutex:
            if len(connections) == workers:
                return
            connections.add(id(connection.connection.driver_connection))
        barrier.wait()

    def count_error(context):
        if context.original_exception.args[:1] == (1213,):
            with mutex:
                deadlocks.append((context.statement or "").split(" ", 1)[0])

    event.listen(database, "before_cursor_execute", align)
    event.listen(database, "handle_error", count_error)
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(lambda operation: operation(), operations))
    finally:
        event.remove(database, "before_cursor_execute", align)
        event.remove(database, "handle_error", count_error)
    assert len(connections) == workers
    assert not deadlocks, deadlocks
    return results


def _household_write(api, account, method, path, body=None):
    return api.request(method, path, json=body, headers={
        "Authorization": f"Bearer {account:043d}",
        "Idempotency-Key": str(uuid4()),
        "X-Space-Id": str(_SHARED_SPACE),
    })


def _activity_rows(database, action):
    with database.connect() as connection:
        return connection.execute(select(ActivityLog.__table__).where(
            ActivityLog.space_id == _SHARED_SPACE, ActivityLog.action == action,
        )).all()


def test_mysql_simultaneous_household_settings_patches(mysql_api, mysql_database):
    _seed_household_accounts(mysql_database)
    edits = {
        "freezer_limit_days": 5,
        "thawed_limit_hours": 25,
        "leftover_reminder_minutes": 20,
        "unrecorded_meal_reminder_minutes": 45,
        "medicine_low_stock_days": 6,
        "due_date_reminder_days": [6, 2],
        "follow_up_reminder_days": 2,
        "vomit_link_hours": 5,
    }

    def patch(account, field, value):
        return _household_write(mysql_api, account, "PATCH", "/api/household-settings", {
            "design_parameters": {field: value},
        })

    responses = _race_space_lock(mysql_database, [
        lambda account=account, field=field, value=value: patch(account, field, value)
        for account, (field, value) in zip(_ACCOUNTS, edits.items(), strict=True)
    ])
    assert [response.status_code for response in responses] == [200] * _WORKERS
    with mysql_database.connect() as connection:
        assert connection.scalar(select(HouseholdSettings.design_parameters).where(
            HouseholdSettings.space_id == _SHARED_SPACE,
        )) == edits
    assert len(_activity_rows(mysql_database, "settings.update")) == _WORKERS


@pytest.mark.parametrize("scenario", ["same_record", "different_records", "purge_and_restore"])
def test_mysql_concurrent_trash_writes(mysql_api, mysql_database, scenario):
    from pet_manager.api.trash import purge_trash
    from test_trash import TRASH_TEST_KIND, TrashTestRecord, registered_trash_table

    _seed_household_accounts(mysql_database)
    table = TrashTestRecord.__table__
    now = utcnow()
    record_ids = [1] if scenario == "same_record" else list(_ACCOUNTS)
    with registered_trash_table(mysql_database):
        with mysql_database.begin() as connection:
            connection.execute(insert(table), [
                {
                    "id": record_id, "space_id": _SHARED_SPACE, "title": f"Record {record_id}",
                    "deleted_at": now - timedelta(days=31 if scenario == "purge_and_restore" and record_id == 8 else 1),
                    "deleted_by_member_id": _SHARED_SPACE,
                }
                for record_id in record_ids
            ])

        def restore(account):
            record_id = 1 if scenario == "same_record" else account
            return _household_write(mysql_api, account, "POST", f"/api/trash/{TRASH_TEST_KIND}/{record_id}/restore")

        accounts = _ACCOUNTS[:-1] if scenario == "purge_and_restore" else _ACCOUNTS
        operations = [lambda account=account: restore(account) for account in accounts]
        if scenario == "purge_and_restore":
            operations.append(lambda: purge_trash(mysql_database))
        results = _race_space_lock(mysql_database, operations)
        responses = results[:len(accounts)]
        if scenario == "same_record":
            assert sorted(response.status_code for response in responses) == [204] + [404] * (_WORKERS - 1)
            assert all(
                response.json()["code"] == "trash_not_found" for response in responses if response.status_code == 404
            )
        else:
            assert [response.status_code for response in responses] == [204] * len(accounts)

        retained = record_ids[:-1] if scenario == "purge_and_restore" else record_ids
        with mysql_database.connect() as connection:
            assert connection.execute(select(table.c.id, table.c.deleted_at).order_by(table.c.id)).all() == [
                (record_id, None) for record_id in retained
            ]
        assert len(_activity_rows(mysql_database, "trash.restore")) == len(retained)


@pytest.mark.parametrize("other", ["cleanup", "join", "leave", "settings"])
def test_mysql_account_cleanup_shares_the_space_lock(mysql_api, mysql_database, other):
    from pet_manager.api.account_cleanup_job import run_account_cleanup
    from pet_manager.api.auth import AccountService
    from pet_manager.api.models import MissingAccount

    _seed_household_accounts(mysql_database)
    now = utcnow()
    with mysql_database.begin() as connection:
        connection.execute(insert(MissingAccount).values(account_id=1, first_missing_at=now - timedelta(days=1)))
        if other == "join":
            invite_id = connection.execute(insert(Invitation).values(
                account_id=9, space_id=_SHARED_SPACE, invited_by_member_id=_SHARED_SPACE,
                name="Joining member", color="#123456",
            )).inserted_primary_key[0]

    def respond(request):
        queried = json.loads(request.content)["account_ids"]
        return httpx.Response(200, json={"existing": [account for account in queried if account != 1]})

    def cleanup():
        async def run():
            async with AsyncClient(transport=httpx.MockTransport(respond), trust_env=False) as client:
                service = AccountService(client, httpx.URL("https://stock.test/api/account"))
                await run_account_cleanup(mysql_database, service, b"k" * 32, now, asyncio.Event())

        asyncio.run(run())

    if other == "cleanup":
        competing = cleanup
    elif other == "join":
        def competing():
            return _household_write(mysql_api, 9, "POST", f"/api/invitations/{invite_id}/accept")
    elif other == "leave":
        def competing():
            return _household_write(mysql_api, 2, "POST", f"/api/spaces/{_SHARED_SPACE}/leave", {})
    else:
        def competing():
            return _household_write(mysql_api, 2, "PATCH", "/api/household-settings", {"day_start_hour": 7})

    _, response = _race_space_lock(mysql_database, [cleanup, competing], space_id=_SHARED_SPACE)
    if other != "cleanup":
        assert response.status_code == (204 if other == "leave" else 200), response.text

    with mysql_database.connect() as connection:
        assert connection.scalar(select(Space.id).where(Space.personal_owner_id == 1)) is None
        assert connection.scalar(select(MissingAccount.account_id)) is None
        members = connection.execute(select(Member.id, Member.account_id, Member.archived_at).where(
            Member.space_id == _SHARED_SPACE,
        )).all()
        actor, = (member for member in members if member.id == _SHARED_SPACE)
        assert actor.account_id is None and actor.archived_at is not None
        expected = set(_ACCOUNTS) - {1}
        if other == "join":
            expected.add(9)
        if other == "leave":
            expected.remove(2)
        assert {member.account_id for member in members if member.archived_at is None} == expected
        if other == "settings":
            assert connection.scalar(select(HouseholdSettings.day_start_hour).where(
                HouseholdSettings.space_id == _SHARED_SPACE,
            )) == 7
        remover = connection.scalar(select(Space.remover_account_id).where(Space.id == _SHARED_SPACE))
        assert remover in expected
    events = _activity_rows(mysql_database, "space.leave")
    system_leave, = (row for row in events if row.source == "system")
    assert system_leave.member_id == _SHARED_SPACE
    assert len(events) == (2 if other == "leave" else 1)
