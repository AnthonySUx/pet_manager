import asyncio
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event, Lock, get_ident
from time import monotonic
from uuid import uuid4

import httpx
import pytest
from alembic import command
from fastapi.testclient import TestClient
from httpx import AsyncClient
from sqlalchemy import event, insert, select, update

from conftest import SERVICE_ID, seed_account, subject
from pet_manager.api import account_cleanup, auth, main
from pet_manager.api.auth import token_hash
from pet_manager.api.models import Account, AccountSession, ActivityLog, DeletedSubject, HouseholdSettings, Invitation, Member, Space, utcnow

_WORKERS = 8
_ROUNDS = 10
_ACCOUNTS = tuple(range(1, _WORKERS + 1))
_CASES = {
    "first_login": ("POST", 201, "INSERT INTO accounts"),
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
def mysql_api(mysql_database, migrate):
    migrate(command.upgrade, "head")

    confirmation = {}

    def stock(request):
        from uuid import UUID

        body = json.loads(request.content)
        if request.url.path == "/internal/v1/grants/redeem":
            if body["kind"] == "confirmation":
                return httpx.Response(200, json=confirmation)
            who = int(body["code"])
            return httpx.Response(200, json={
                "service_id": SERVICE_ID, "kind": "login", "account_id": subject(who),
                "session_version": 1, "display_name": f"Account {who}", "locale": "en",
            })
        if request.url.path == "/internal/v1/accounts/status":
            return httpx.Response(200, json={
                "service_id": SERVICE_ID,
                "accounts": [
                    {"account_id": item, "state": "deleted"} if item == subject(4) else
                    {"account_id": item, "state": "active", "session_version": 1}
                    for item in body["account_ids"]
                ],
            })
        who = UUID(body["account_id"]).int
        members = set(range(1, 13)) | {who}
        return httpx.Response(200, json={"households": [
            {"id": source_id, "name": f"Stock {source_id}",
             "members": [
                 {"account_id": subject(member), "name": f"Account {member}", "color": "#123456"}
                 for member in sorted(members)
             ]}
            for source_id in range(100, 100 + _ROUNDS * _WORKERS)
        ]})

    with TestClient(main.create_app(engine=mysql_database, transport=httpx.MockTransport(stock), run_jobs=False),
                    raise_server_exceptions=False) as client:
        client.confirmation = confirmation
        yield client


def _ensure_account(connection, owner):
    if connection.scalar(select(Account.id).where(Account.id == owner)) is None:
        seed_account(connection, owner, display_name=f"Account {owner}", ui_locale="en")
        now = utcnow()
        connection.execute(insert(AccountSession).values(
            account_id=owner, token_hash=token_hash(f"{owner:043d}"), device_name="Existing test device",
            session_version=1, created_at=now, last_used_at=now,
        ))


def _seed_space(connection, space_id, owner, *, kind="shared"):
    _ensure_account(connection, owner)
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
        return [
            (number, "/api/auth/session", {"code": f"{number:043d}", "verifier": "v" * 43, "device_name": "MySQL"})
            for account in _ACCOUNTS if (number := account + round_number * _WORKERS)
        ]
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
        assert len({response.json()["account"]["id"] for response in responses}) == _WORKERS
        assert len({response.json()["token"] for response in responses}) == _WORKERS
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


def _race_space_lock(database, operations, *, space_id=None, checkpoint="SELECT spaces.id,"):
    workers = len(operations)
    barrier = Barrier(workers, timeout=10)
    mutex = Lock()
    connections = set()
    deadlocks = []

    def align(connection, _cursor, statement, parameters, _context, _many):
        if not statement.startswith(checkpoint) or "FOR UPDATE" not in statement:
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
    from uuid import UUID
    from pet_manager.api.account_client import AccountService
    from pet_manager.api.account_sync import AccountSync

    _seed_household_accounts(mysql_database)
    now = utcnow()
    with mysql_database.begin() as connection:
        connection.execute(update(Account).where(Account.id == 1).values(state="deleted", deleted_seen_at=now - timedelta(days=1)))
        if other == "join":
            _ensure_account(connection, 9)
            invite_id = connection.execute(insert(Invitation).values(
                account_id=9, space_id=_SHARED_SPACE, invited_by_member_id=_SHARED_SPACE,
                name="Joining member", color="#123456",
            )).inserted_primary_key[0]

    def respond(request):
        queried = json.loads(request.content)["account_ids"]
        return httpx.Response(200, json={"service_id": SERVICE_ID, "accounts": [{"account_id": item, "state": "deleted"} for item in queried]})

    def cleanup():
        async def run():
            async with AsyncClient(transport=httpx.MockTransport(respond), trust_env=False) as client:
                service = AccountService(client, httpx.URL("https://account.test"), UUID(SERVICE_ID), b"k" * 32)
                await AccountSync(mysql_database, service, lambda: now).cleanup_once()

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

    checkpoint = "SELECT accounts.id," if other == "cleanup" else "SELECT spaces.id,"
    _, response = _race_space_lock(
        mysql_database, [cleanup, competing], space_id=1 if other == "cleanup" else _SHARED_SPACE, checkpoint=checkpoint,
    )
    if other != "cleanup":
        assert response.status_code == (204 if other == "leave" else 200), response.text

    with mysql_database.connect() as connection:
        assert connection.scalar(select(Space.id).where(Space.personal_owner_id == 1)) is None
        assert connection.scalar(select(DeletedSubject.subject)) == subject(1)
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



def test_mysql_mixed_login_sync_and_household_writes_have_no_deadlocks(mysql_api, mysql_database):
    _seed_household_accounts(mysql_database)
    now = utcnow()
    with mysql_database.begin() as connection:
        connection.execute(update(Space).where(Space.id == _SHARED_SPACE).values(source_space_id=100))
        connection.execute(update(Account).where(Account.id == 4).values(
            state="deleted", deleted_seen_at=now - timedelta(days=1),
        ))
        _ensure_account(connection, 9)
        invite_id = connection.execute(insert(Invitation).values(
            account_id=9, space_id=_SHARED_SPACE, invited_by_member_id=_SHARED_SPACE,
            name="Pending member", color="#123456",
        )).inserted_primary_key[0]
        member_id = connection.scalar(select(Member.id).where(
            Member.space_id == _SHARED_SPACE, Member.account_id == 6,
        ))

    mysql_api.confirmation.update(
        service_id=SERVICE_ID, kind="confirmation", account_id=subject(1), session_version=1,
        action="space.remove_member", resource={"space_id": _SHARED_SPACE, "member_id": member_id},
    )
    group = f"/api/spaces/{_SHARED_SPACE}"
    sync = mysql_api.app.state.account_sync
    calls = [
        lambda: mysql_api.post("/api/auth/session", json={
            "code": f"{11:043d}", "verifier": "v" * 43, "device_name": "Mixed",
        }).status_code,
        lambda: mysql_api.portal.call(sync.poll_once),
        lambda: mysql_api.portal.call(sync.cleanup_once),
        lambda: _household_write(mysql_api, 2, "POST", group + "/invites", {
            "type": "members", "account_ids": [subject(10)],
        }).status_code,
        lambda: _household_write(mysql_api, 9, "POST", f"/api/invitations/{invite_id}/accept").status_code,
        lambda: _household_write(mysql_api, 5, "POST", group + "/leave", {}).status_code,
        lambda: mysql_api.delete(f"{group}/members/{member_id}", headers={
            "Authorization": f"Bearer {1:043d}", "Idempotency-Key": str(uuid4()), "X-Action-Confirmation": "c" * 43,
        }).status_code,
    ]
    reached = Barrier(len(calls), timeout=10)
    deadlocks = []

    def capture(context):
        if context.original_exception.args[:1] == (1213,):
            deadlocks.append(context.statement)

    def run(operation):
        reached.wait()
        return operation()

    event.listen(mysql_database, "handle_error", capture)
    try:
        with ThreadPoolExecutor(max_workers=len(calls)) as pool:
            results = list(pool.map(run, calls))
    finally:
        event.remove(mysql_database, "handle_error", capture)
    assert results == [201, None, None, 201, 200, 204, 204]
    assert not deadlocks
    with mysql_database.connect() as connection:
        assert connection.scalar(select(DeletedSubject.subject)) == subject(4)
        assert set(connection.scalars(select(Member.account_id).where(
            Member.space_id == _SHARED_SPACE, Member.archived_at.is_(None),
        ))) == {1, 2, 3, 7, 8, 9}
        target = connection.scalar(select(Account.id).where(Account.subject == subject(10)))
        assert connection.scalar(select(Invitation.account_id).where(Invitation.space_id == _SHARED_SPACE)) == target


@pytest.mark.parametrize("operation", ["revoke_others", "clean_account"])
def test_mysql_expired_session_prune_and_account_session_deletion(mysql_api, mysql_database, operation):
    now = utcnow()
    with mysql_database.begin() as connection:
        _ensure_account(connection, 1)
        _ensure_account(connection, 2)
        current_id = connection.scalar(select(AccountSession.id).where(AccountSession.account_id == 1))
        # Rows for a different account make the account_id index selective, as it is in production.
        connection.execute(insert(AccountSession), [
            {
                "account_id": 2, "token_hash": token_hash(f"foreign-{number:035d}"), "device_name": "Other account",
                "session_version": 1, "created_at": now, "last_used_at": now,
            }
            for number in range(128)
        ])
        foreign_ids = set(connection.scalars(select(AccountSession.id).where(AccountSession.account_id == 2)))
        cutoff = now - auth.SESSION_LIFETIME
        expired_id = connection.execute(insert(AccountSession).values(
            account_id=1, token_hash=token_hash("x" * 43), device_name="Expired device",
            session_version=1, created_at=cutoff, last_used_at=cutoff,
        )).inserted_primary_key[0]
        if operation == "clean_account":
            connection.execute(update(Account).where(Account.id == 1).values(
                state="deleted", deleted_seen_at=now - timedelta(days=1),
            ))

    prune_locked = Event()
    release_prune = Event()
    competing_statement = Event()
    prune_thread = None
    competing_connection = None
    deadlocks = []

    def hold_prune(_connection, _cursor, statement, _params, _context, _many):
        if get_ident() == prune_thread and "FROM account_sessions" in statement and "FOR UPDATE" in statement:
            prune_locked.set()
            assert release_prune.wait(15)

    def identify_delete(connection, _cursor, statement, params, _context, _many):
        nonlocal competing_connection
        if get_ident() == prune_thread:
            return
        row_lock = (
            "FROM account_sessions" in statement and "FOR UPDATE" in statement and expired_id in params.values()
        )
        bulk_delete = statement.startswith(("DELETE FROM account_sessions", "DELETE FROM accounts"))
        if row_lock or bulk_delete:
            competing_connection = connection.connection.driver_connection.thread_id()
            competing_statement.set()

    def capture(context):
        if context.original_exception.args[:1] == (1213,):
            deadlocks.append(context.original_exception.args)

    def prune():
        nonlocal prune_thread
        prune_thread = get_ident()
        auth.prune_expired_sessions(mysql_database, lambda: now)

    def compete():
        if operation == "clean_account":
            return account_cleanup.clean_account(mysql_database, 1, now)
        return mysql_api.post("/api/auth/sessions/revoke-others", headers={"Authorization": f"Bearer {1:043d}"})

    event.listen(mysql_database, "after_cursor_execute", hold_prune)
    event.listen(mysql_database, "before_cursor_execute", identify_delete)
    event.listen(mysql_database, "handle_error", capture)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            pruning = pool.submit(prune)
            try:
                assert prune_locked.wait(5)
                competing = pool.submit(compete)
                assert competing_statement.wait(5)
                # Observe the competing statement waiting in MySQL while the primary key is
                # held. SHOW PROCESSLIST can see this user's connections without extra grants.
                deadline = monotonic() + 5
                with mysql_database.connect() as observer:
                    while monotonic() < deadline:
                        rows = observer.exec_driver_sql("SHOW FULL PROCESSLIST").mappings()
                        if any(row["Id"] == competing_connection and row["Command"] == "Query"
                               and row["Time"] >= 1 for row in rows):
                            break
                    else:
                        pytest.fail("MySQL never showed the competing session deletion waiting")
            finally:
                release_prune.set()
            failures = [future.exception(timeout=5) for future in (pruning, competing)]
            assert not deadlocks, f"MySQL deadlocks: {deadlocks}"
            assert failures == [None, None]
            response = competing.result()
    finally:
        event.remove(mysql_database, "after_cursor_execute", hold_prune)
        event.remove(mysql_database, "before_cursor_execute", identify_delete)
        event.remove(mysql_database, "handle_error", capture)

    with mysql_database.connect() as connection:
        sessions = set(connection.scalars(select(AccountSession.id)))
        if operation == "revoke_others":
            assert response.status_code == 204
            assert sessions == foreign_ids | {current_id}
        else:
            assert sessions == foreign_ids
            assert connection.scalar(select(Account.id).where(Account.id == 1)) is None
            assert connection.scalar(select(DeletedSubject.subject)) == subject(1)
