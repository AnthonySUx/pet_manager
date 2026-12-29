import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from threading import Barrier, Event, Lock, get_ident
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, inspect, select
from sqlalchemy.exc import IntegrityError

from pet_manager.api import main, space_services as service
from pet_manager.api.models import ActivityLog, Base, HouseholdSettings, Member, Space, WriteReceipt, utcnow
from pet_manager.api.space_scope import SpaceSession, use_space
from conftest import SERVICE_ID, seed_account, subject

ACCOUNTS = dict(zip("abcdefg", enumerate(("Lin", "Mei", "Rui", "Aki", "Ana", "Kai", "Ira"), 1)))
_CONFIRMATIONS = {}


def account_upstream(upstream, *, imported_names=False):
    payload = json.loads(upstream.content)
    if payload["kind"] == "login":
        account_id, name = ACCOUNTS[payload["code"][0]]
        if imported_names and account_id == 2:
            name = "Lin"
        return httpx.Response(200, json={
            "service_id": SERVICE_ID, "kind": "login", "account_id": subject(account_id),
            "display_name": name, "locale": "en", "session_version": 1,
        })
    claims = _CONFIRMATIONS.get(payload["code"])
    if claims is None:
        return httpx.Response(403, json={"code": "grant_invalid"})
    return httpx.Response(200, json=claims)


def configured_api(app, monkeypatch, *, stock=None):
    original = httpx.AsyncClient

    def respond(upstream):
        if upstream.url.host == "account.test":
            return account_upstream(upstream, imported_names=stock is not None)
        assert stock is not None
        return stock(upstream)

    def transport_client(**options):
        options["transport"] = httpx.MockTransport(respond)
        return original(**options)

    monkeypatch.setattr(main.httpx, "AsyncClient", transport_client)
    return TestClient(app, raise_server_exceptions=False)


def seed_identities(database):
    with database.begin() as connection:
        for number, _ in ACCOUNTS.values():
            seed_account(connection, number)


@pytest.fixture
def api(app, migrated_database, monkeypatch):
    seed_identities(migrated_database)
    with configured_api(app, monkeypatch) as client:
        yield client


def session_token(api, who):
    if who not in ACCOUNTS:
        return who * 43
    sessions = api.__dict__.setdefault("test_sessions", {})
    if who not in sessions:
        login = api.post("/api/auth/session", json={"code": who * 43, "verifier": "v" * 43, "device_name": "Test"})
        assert login.status_code == 201, login.text
        sessions[who] = login.json()["token"]
    return sessions[who]


def request(api, method, path, *, who="a", body=None, space=None, key=None, confirmation=None):
    headers = {}
    if who is not None:
        headers["Authorization"] = "Bearer " + session_token(api, who)
    if method != "GET":
        headers["Idempotency-Key"] = key or str(uuid4())
    if space is not None:
        headers["X-Space-Id"] = str(space)
    if confirmation is not None:
        headers["X-Action-Confirmation"] = confirmation
    return api.request(method, path, headers=headers, json=body)


def error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["code"] == code
    assert set(response.json()) == {"code", "detail", "params"}


def create(api, *, who="a", name="Home", **body):
    response = request(api, "POST", "/api/spaces", who=who, body={"name": name, **body})
    assert response.status_code == 201, response.text
    return response.json()


def join(database, space, person, name):
    with SpaceSession(database, autoflush=False) as db:
        service.lock_space(db, space)
        with use_space(db, space):
            member = service.add_member(db, person, name)
            member_id = member.id
            db.commit()
            return member_id


def token(space, member, **updates):
    from secrets import token_urlsafe

    code = token_urlsafe(32)
    claims = {
        "service_id": SERVICE_ID, "kind": "confirmation", "account_id": subject(1),
        "action": "space.remove_member", "resource": {"space_id": space, "member_id": member},
        "session_version": 1,
    }
    claims.update(updates)
    _CONFIRMATIONS[code] = claims
    return code


def data(database, model, *conditions):
    with database.connect() as connection:
        return connection.execute(select(model.__table__).where(*conditions)).mappings().all()


def test_space_list_creates_only_own_personal_space(api, migrated_database):
    for person, status, code in [(None, 401, "session_invalid"), ("x", 401, "session_invalid")]:
        error(request(api, "GET", "/api/spaces", who=person), status, code)
    assert data(migrated_database, Space) == []
    personal, = request(api, "GET", "/api/spaces").json()
    assert personal == {
        "id": personal["id"], "kind": "personal", "name": "Lin", "member_id": personal["member_id"],
        "member_count": 1, "can_remove": False, "imported": False,
    }
    home = create(api, timezone="Asia/Tokyo")
    other, = request(api, "GET", "/api/spaces", who="b").json()
    assert other["name"] == "Mei"
    assert request(api, "GET", "/api/spaces").json() == [personal, home]
    settings = {row.space_id: row.timezone for row in data(migrated_database, HouseholdSettings)}
    assert settings == {personal["id"]: None, other["id"]: None, home["id"]: "Asia/Tokyo"}
    event_row, = data(migrated_database, ActivityLog)
    assert (event_row.action, event_row.member_id, event_row.space_id) == (
        "space.create", home["member_id"], home["id"],
    )


@pytest.mark.parametrize("method,path,body,scoped", [
    ("GET", "/api/spaces", None, False),
    ("POST", "/api/spaces", {"name": "Home"}, False),
    ("PATCH", "/api/spaces/1", {"name": "Home"}, False),
    ("POST", "/api/spaces/1/leave", {}, False),
    ("DELETE", "/api/spaces/1/members/1", None, False),
    ("GET", "/api/members", None, True),
    ("PATCH", "/api/members/1", {"name": "Lin"}, True),
])
def test_every_route_handles_auth_failures(api, migrated_database, method, path, body, scoped):
    for who, status, code in [(None, 401, "session_invalid"), ("x", 401, "session_invalid")]:
        response = request(
            api, method, path, who=who, body=body, space=1 if scoped else None, confirmation="A" * 43,
        )
        error(response, status, code)
    assert not data(migrated_database, Space)
    assert not data(migrated_database, WriteReceipt)


def test_creation_validates_timezones_and_name(api):
    created = create(api, name="  Home  ", timezone="Etc/UTC")
    assert created["name"] == "Home"
    assert created["kind"] == "shared" and created["can_remove"] and not created["imported"]
    for zone in ["asia/Tokyo", " Asia/Tokyo", "Not/A_Zone", ""]:
        error(request(api, "POST", "/api/spaces", body={"name": "Home", "timezone": zone}), 422, "timezone_invalid")
    for body in [{}, {"name": "   "}, {"name": "x" * 101}, {"name": "Home", "timezone": None}]:
        error(request(api, "POST", "/api/spaces", body=body), 422, "validation_error")


def test_rename_checks_membership_and_patch_format(api, migrated_database):
    home = create(api)["id"]
    path = f"/api/spaces/{home}"
    join(migrated_database, home, 2, "Mei")
    response = request(api, "PATCH", path, who="b", body={"name": "  New home  "})
    assert response.status_code == 200 and response.json()["name"] == "New home"
    error(request(api, "PATCH", path, who="c", body={"name": "Foreign"}), 404, "space_not_found")
    personal = request(api, "GET", "/api/spaces").json()[0]["id"]
    assert request(api, "PATCH", f"/api/spaces/{personal}", body={"name": "Mine"}).json()["name"] == "Mine"
    for space in ("unknown", "0", "2147483648", "9" * 99):
        error(request(api, "PATCH", f"/api/spaces/{space}", body={"name": "New"}), 404, "space_not_found")
    for body in ({}, {"name": None}, {"name": "Mine", "extra": 1}, {"name": "  "}):
        error(request(api, "PATCH", path, body=body), 422, "validation_error")


def test_members_routes_require_current_membership_and_never_cross_space(api, migrated_database):
    home = create(api)
    other = create(api, who="c")
    home_id = home["id"]
    mei = join(migrated_database, home_id, 2, "Mei")
    for method, path, body in [
        ("GET", "/api/members", None),
        ("PATCH", f"/api/members/{home['member_id']}", {"name": "Lin"}),
    ]:
        error(request(api, method, path, body=body), 422, "space_required")
        for invalid in ("999999", "2147483648", "-1", "x", "9" * 90, other["id"]):
            error(request(api, method, path, space=invalid, body=body), 404, "space_not_found")
    output = request(api, "GET", "/api/members", space=home_id)
    assert output.status_code == 200
    assert [item["id"] for item in output.json()] == [home["member_id"], mei]
    assert all(
        set(item) == {"id", "name", "color", "position", "joined_at", "archived"}
        and item["joined_at"].endswith("Z") and not item["archived"]
        for item in output.json()
    )
    error(request(api, "PATCH", f"/api/members/{mei}", space=home_id, body={"name": "new"}), 403, "member_not_self")
    error(request(api, "PATCH", f"/api/members/{other['member_id']}", space=home_id, body={"name": "new"}), 404, "member_not_found")


def test_member_names_use_nfkc_casefold_and_exclude_archived(api, migrated_database):
    home = create(api)["id"]
    mei = join(migrated_database, home, 2, "Mei")
    collision = join(migrated_database, home, 3, "ＬＩＮ")
    assert request(api, "GET", "/api/members", space=home).json()[-1]["name"] == "ＬＩＮ（2）"
    path = f"/api/members/{mei}"
    error(request(api, "PATCH", path, who="b", space=home, body={"name": "  ｌｉＮ "}), 422, "member_name_taken")
    for body in ({}, {"name": None}, {"color": None}, {"color": "#12345"}, {"name": "x" * 31}, {"name": "Mei", "other": 3}):
        error(request(api, "PATCH", path, who="b", space=home, body=body), 422, "validation_error")
    response = request(api, "PATCH", path, who="b", space=home, body={"name": "  New  ", "color": "#12ABef"})
    assert response.status_code == 200
    assert (response.json()["name"], response.json()["color"]) == ("New", "#12ABef")
    assert request(api, "POST", f"/api/spaces/{home}/leave", who="c", body={}).status_code == 204
    assert request(api, "PATCH", path, who="b", space=home, body={"name": "LIN（2）"}).status_code == 200
    assert collision not in {value["id"] for value in request(api, "GET", "/api/members", space=home).json()}
    archived, = [value for value in request(api, "GET", "/api/members?include_archived=true", space=home).json()
                 if value["archived"]]
    assert archived["id"] == collision
    row, = data(migrated_database, Member, Member.id == collision)
    assert row.account_id is None and row.archived_at is not None


def test_leave_replay_and_stale_patch_membership(api, migrated_database):
    home = create(api)["id"]
    mei = join(migrated_database, home, 2, "Mei")
    leave = f"/api/spaces/{home}/leave"
    rename_key, edit_key, leave_key = (str(uuid4()) for _ in range(3))
    def rename():
        return request(api, "PATCH", f"/api/spaces/{home}", who="b", body={"name": "Renamed"}, key=rename_key)

    def edit():
        return request(api, "PATCH", f"/api/members/{mei}", who="b", space=home, body={"name": "Mei"}, key=edit_key)

    assert rename().status_code == edit().status_code == 200
    for replayed in (False, True):
        response = request(api, "POST", leave, who="b", body={}, key=leave_key)
        assert response.status_code == 204 and response.content == b""
        assert response.headers.get("idempotency-replayed") == ("true" if replayed else None)
    error(rename(), 404, "space_not_found")
    error(edit(), 404, "space_not_found")
    error(request(api, "POST", leave, who="b", body={}), 404, "space_not_found")
    events = data(migrated_database, ActivityLog, ActivityLog.action == "space.leave")
    assert len(events) == 1 and events[0].member_id == mei



def test_removal_rights_use_join_time_then_member_id(api, migrated_database):
    home = create(api)["id"]
    mei = join(migrated_database, home, 2, "Mei")
    rui = join(migrated_database, home, 3, "Rui")
    aki = join(migrated_database, home, 4, "Aki")
    with migrated_database.begin() as connection:
        timestamp = utcnow()
        connection.execute(Member.__table__.update().where(Member.id.in_([rui, aki])).values(joined_at=timestamp))
        connection.execute(Member.__table__.update().where(Member.id == mei).values(joined_at=timestamp + timedelta(days=1)))
    assert request(api, "POST", f"/api/spaces/{home}/leave", body={}).status_code == 204
    space, = data(migrated_database, Space, Space.id == home)
    assert space.remover_account_id == 3
    rui_spaces = request(api, "GET", "/api/spaces", who="c").json()
    assert [space["kind"] for space in rui_spaces] == ["personal", "shared"]
    assert rui_spaces[0]["id"] > home and rui_spaces[1]["can_remove"]


def test_last_leave_confirmation_cascades_without_reusing_ids(api, migrated_database):
    other = create(api, who="b")
    home = create(api)
    home_id = home["id"]
    assert home_id == max(row.id for row in data(migrated_database, Space))
    assert home["member_id"] == max(row.id for row in data(migrated_database, Member))
    path = f"/api/spaces/{home_id}/leave"
    personal = request(api, "GET", "/api/spaces").json()[0]["id"]
    error(request(api, "POST", f"/api/spaces/{personal}/leave", body={}), 409, "personal_space_locked")
    error(request(api, "POST", path, body={}), 409, "last_member_confirmation_required")
    error(request(api, "POST", path, body={"delete_household": "true"}), 422, "validation_error")
    assert {row.action for row in data(migrated_database, ActivityLog, ActivityLog.space_id == home_id)} == {"space.create"}
    for who, space_id in [("a", home_id), ("b", other["id"])]:
        invite = request(api, "POST", f"/api/spaces/{space_id}/invites", who=who, body={"type": "code"})
        assert invite.status_code == 201, invite.text
    key = str(uuid4())
    first = request(api, "POST", path, body={"delete_household": True}, key=key)
    replay = request(api, "POST", path, body={"delete_household": True}, key=key)
    assert first.status_code == replay.status_code == 204
    assert replay.headers["idempotency-replayed"] == "true"
    inspector = inspect(migrated_database)
    tables = [table for table in Base.metadata.tables.values() if "space_id" in table.c]
    with migrated_database.connect() as connection:
        for table in tables:
            assert any(
                fk["constrained_columns"] == ["space_id"] and fk["referred_table"] == "spaces"
                and fk["options"].get("ondelete", "").upper() == "CASCADE"
                for fk in inspector.get_foreign_keys(table.name)
            )
            assert connection.scalar(select(func.count()).select_from(table).where(table.c.space_id == home_id)) == 0
            other_count = 2 if table is ActivityLog.__table__ else 1
            assert connection.scalar(select(func.count()).select_from(
                table,
            ).where(table.c.space_id == other["id"])) == other_count
    assert data(migrated_database, Space, Space.id == home_id) == []
    newest = create(api)
    assert newest["id"] > max(home_id, other["id"])
    assert newest["member_id"] > max(home["member_id"], other["member_id"])


def test_removal_checks_order_and_replays(api, migrated_database):
    home = create(api)
    home_id = home["id"]
    mei = join(migrated_database, home_id, 2, "Mei")
    item = f"/api/spaces/{home_id}/members/{mei}"
    personal = request(api, "GET", "/api/spaces").json()[0]
    error(request(api, "DELETE", item, who="c", confirmation="A" * 43), 404, "space_not_found")
    error(request(api, "DELETE", f"/api/spaces/{personal['id']}/members/{mei}", confirmation="A" * 43), 409, "personal_space_locked")
    error(request(api, "DELETE", item, who="b", confirmation="A" * 43), 403, "removal_not_allowed")
    error(request(api, "DELETE", f"/api/spaces/{home_id}/members/{home['member_id']}", confirmation="A" * 43), 403, "removal_not_allowed")
    error(request(api, "DELETE", f"/api/spaces/{home_id}/members/2147483648", confirmation="A" * 43), 404, "member_not_found")
    missing = request(api, "DELETE", item)
    error(missing, 422, "validation_error")
    assert missing.json()["params"] == {
        "errors": [{"loc": ["header", "X-Action-Confirmation"], "type": "missing"}],
    }
    key = str(uuid4())
    confirmation = token(home_id, mei)
    for attempt in range(2):
        response = request(api, "DELETE", item, confirmation=confirmation, key=key)
        assert response.status_code == 204 and response.content == b""
        assert response.headers.get("idempotency-replayed") == ("true" if attempt else None)
    error(request(api, "DELETE", item, key=key), 422, "validation_error")
    error(request(api, "DELETE", item, confirmation=confirmation), 404, "member_not_found")
    event_row, = data(migrated_database, ActivityLog, ActivityLog.action == "space.remove")
    assert event_row.changes == {"member_id": mei}
    assert confirmation not in repr(data(migrated_database, WriteReceipt))


@pytest.mark.parametrize("changes", [
    {"account_id": subject(2)}, {"service_id": subject(432)}, {"kind": "login"},
    {"action": "space.leave"}, {"resource": {"space_id": 99, "member_id": 1}},
])
def test_invalid_confirmation_is_rejected(api, migrated_database, changes):
    home = create(api)["id"]
    member = join(migrated_database, home, 2, "Mei")
    path = f"/api/spaces/{home}/members/{member}"
    error(request(api, "DELETE", path, confirmation=token(home, member, **changes)), 403, "confirmation_invalid")
    assert data(migrated_database, Member, Member.id == member)[0].account_id == 2


@pytest.mark.parametrize("method,path,body", [
    ("POST", "/api/spaces", {"name": "Home"}),
    ("PATCH", "/api/spaces/{space}", {"name": "Home again"}),
    ("POST", "/api/spaces/{space}/leave", {}),
    ("DELETE", "/api/spaces/{space}/members/{target}", None),
    ("PATCH", "/api/members/{actor}", {"name": "New name"}),
])
def test_each_write_exposes_idempotency_errors(api, migrated_database, monkeypatch, method, path, body):
    home = create(api)
    space = home["id"]
    member = home["member_id"]
    target = join(migrated_database, space, 2, "Mei")
    path = path.format(space=space, target=target, actor=member)
    options = {
        "space": space if path.startswith("/api/members/") else None,
        "confirmation": token(space, target) if method == "DELETE" else None,
    }
    error(request(api, method, path, body=body, key="not-a-uuid", **options), 422, "idempotency_key_invalid")
    reused = str(uuid4())
    assert request(api, "POST", "/api/spaces", body={"name": "First"}, key=reused).status_code == 201
    error(request(api, method, path, body=body, key=reused, **options), 422, "idempotency_key_reused")

    def fail(*args):
        raise RuntimeError("Synthetic response storage failure")

    monkeypatch.setattr("pet_manager.api.idempotency._save_response", fail)
    key = str(uuid4())
    assert request(api, method, path, body=body, key=key, **options).is_success
    error(request(api, method, path, body=body, key=key, **options), 409, "request_already_applied")


@contextmanager
def compete(database, prefix: str, workers: int):
    barrier = Barrier(workers, timeout=15)
    threads = set()
    connections = set()
    lock = Lock()
    phase = "before_cursor_execute"
    if database.dialect.name == "sqlite":
        prefix = "BEGIN IMMEDIATE"

    def intercept(connection, _cursor, statement, _params, _context, _many):
        if prefix not in statement:
            return
        with lock:
            worker = get_ident()
            first = worker not in threads
            threads.add(worker)
            if first:
                connections.add(id(connection.connection.driver_connection))
        if first:
            barrier.wait()

    event.listen(database, phase, intercept)
    try:
        yield
    finally:
        event.remove(database, phase, intercept)
    assert len(threads) >= workers
    assert len(connections) >= workers


@pytest.mark.parametrize("database", ["file"], indirect=True)
def test_six_first_requests_create_one_personal_space(api, migrated_database):
    with ThreadPoolExecutor(max_workers=6) as pool:
        responses = list(pool.map(
            lambda _: api.post("/api/auth/session", json={
                "code": "a" * 43, "verifier": "v" * 43, "device_name": "Concurrent",
            }), range(6),
        ))
    assert all(response.status_code == 201 for response in responses), [response.text for response in responses]
    assert len({response.json()["token"] for response in responses}) == 6
    assert len(data(migrated_database, Space)) == len(data(migrated_database, Member)) == 1


@pytest.mark.parametrize("database", ["file"], indirect=True)
def test_last_two_members_leave_with_at_most_one_success(api, migrated_database):
    home = create(api)["id"]
    join(migrated_database, home, 2, "Mei")
    for who in "ab":
        session_token(api, who)
    with compete(migrated_database, "INSERT INTO write_receipts", 2):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda who: request(api, "POST", f"/api/spaces/{home}/leave", who=who, body={}), "ab"))
    assert sorted(result.status_code for result in results) == [204, 409], [result.text for result in results]
    error(next(result for result in results if result.status_code == 409), 409, "last_member_confirmation_required")
    remaining, = data(migrated_database, Member, Member.space_id == home, Member.archived_at.is_(None))
    space, = data(migrated_database, Space, Space.id == home)
    assert space.remover_account_id == remaining.account_id


@pytest.mark.parametrize("database", ["file"], indirect=True)
def test_confirmed_last_departure_rechecks_after_concurrent_join(api, migrated_database):
    home = create(api)["id"]
    locked, departure = Event(), Event()

    def observe(_conn, _cursor, statement, _params, _context, _many):
        if "INSERT INTO write_receipts" in statement or statement == "BEGIN IMMEDIATE":
            departure.set()

    def concurrent_join():
        with SpaceSession(migrated_database) as db:
            service.lock_space(db, home)
            locked.set()
            assert departure.wait(15)
            with use_space(db, home):
                service.add_member(db, 2, "Mei")
                db.commit()

    event.listen(migrated_database, "before_cursor_execute", observe)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            joiner = pool.submit(concurrent_join)
            assert locked.wait(15)
            leaving = pool.submit(request, api, "POST", f"/api/spaces/{home}/leave", body={"delete_household": True})
            assert leaving.result(timeout=25).status_code == 204
            joiner.result(timeout=25)
    finally:
        event.remove(migrated_database, "before_cursor_execute", observe)
    remaining, = data(migrated_database, Member, Member.space_id == home, Member.archived_at.is_(None))
    space, = data(migrated_database, Space, Space.id == home)
    assert space.remover_account_id == remaining.account_id == 2


@pytest.mark.parametrize("database", ["file"], indirect=True)
def test_concurrent_departures_only_transfer_rights_to_remaining_member(api, migrated_database):
    home = create(api)["id"]
    join(migrated_database, home, 2, "Mei")
    join(migrated_database, home, 3, "Rui")
    for who in "ab":
        session_token(api, who)
    with compete(migrated_database, "INSERT INTO write_receipts", 2):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda who: request(api, "POST", f"/api/spaces/{home}/leave", who=who, body={}), "ab"))
    assert all(result.status_code == 204 for result in results), [result.text for result in results]
    remaining, = data(migrated_database, Member, Member.space_id == home, Member.archived_at.is_(None))
    space, = data(migrated_database, Space, Space.id == home)
    assert space.remover_account_id == remaining.account_id == 3


def test_personal_unique_constraint_and_generated_owner(api, migrated_database):
    personal = request(api, "GET", "/api/spaces").json()[0]
    create(api)
    create(api)
    values = {"kind": "personal", "name": "Duplicate", "created_by_account_id": 1}
    with pytest.raises(IntegrityError), migrated_database.begin() as connection:
        connection.execute(Space.__table__.insert().values(**values))
    assert personal["kind"] == "personal"


def test_remove_member_idempotency_key_still_requires_lowercase(api, migrated_database):
    home = create(api)["id"]
    member = join(migrated_database, home, 2, "Mei")
    path = f"/api/spaces/{home}/members/{member}"
    confirmation = token(home, member)
    key = "abcdef00-1234-4567-89ab-cdef01234567"
    error(request(api, "DELETE", path, confirmation=confirmation, key=key.upper()), 422, "idempotency_key_invalid")
    assert data(migrated_database, Member, Member.id == member)[0].account_id == 2
    assert request(api, "DELETE", path, confirmation=confirmation, key=key).status_code == 204
