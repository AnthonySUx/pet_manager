from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Lock
from uuid import uuid4

import httpx
import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import event, insert

from pet_manager.api import main
from pet_manager.api.models import HouseholdSettings, Invitation, Member, Space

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
