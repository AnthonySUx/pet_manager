from base64 import urlsafe_b64encode
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, insert

from pet_manager.api.models import ActivityLog
from test_spaces import api as spaces_api
from test_spaces import create, error, join, request

api = spaces_api

_PATH = "/api/activity"
_TIME = datetime(2026, 12, 25, 6, 30, 0, 678901)


def _record(database, space, occurred_at, *, member=None, action="example.update"):
    with database.begin() as connection:
        result = connection.execute(insert(ActivityLog).values(
            space_id=space, member_id=member, occurred_at=occurred_at, operation_id=str(uuid4()),
            source="app" if member is not None else "system", action=action, entity_type="example",
            entity_id="51", changes={"label": ["before", "after"]},
        ))
        return result.inserted_primary_key[0]


def _list(api, space, *, query="", who="a"):
    response = request(api, "GET", _PATH + query, space=space, who=who)
    assert response.status_code == 200, response.text
    return response.json()


def _personal(api):
    response = request(api, "GET", "/api/spaces")
    assert response.status_code == 200
    return response.json()[0]["id"]


def test_cursor_preserves_ties_precision_and_older_entries(api, migrated_database):
    space = _personal(api)
    oldest = _record(migrated_database, space, _TIME - timedelta(microseconds=1))
    tied = [_record(migrated_database, space, _TIME) for _ in range(5)]
    newest = _record(migrated_database, space, _TIME + timedelta(microseconds=1))
    page = _list(api, space, query="?limit=2")
    seen = [row["id"] for row in page["items"]]
    assert seen == [newest, tied[-1]]
    assert len(page["next_cursor"]) <= 128
    assert page["items"][1]["occurred_at"] == "2026-12-25T06:30:00.678901Z"

    # A new entry at the same clock time sorts before the page boundary.
    added = _record(migrated_database, space, _TIME)
    while page["next_cursor"] is not None:
        page = _list(api, space, query=f"?limit=2&cursor={page['next_cursor']}")
        seen.extend(row["id"] for row in page["items"])
    assert seen == [newest, *reversed(tied), oldest]
    assert added not in seen

    cursor = _list(api, space, query="?limit=1")["next_cursor"]
    other = create(api)["id"]
    other_entry = _record(migrated_database, other, _TIME - timedelta(days=1))
    assert [row["id"] for row in _list(api, other, query=f"?cursor={cursor}")["items"]] == [other_entry]


def test_member_filter_resolves_current_archived_and_missing_authors(api, migrated_database):
    home = create(api)["id"]
    member = join(migrated_database, home, 2, "Previous")
    activity_id = _record(migrated_database, home, _TIME, member=member)
    system_id = _record(migrated_database, home, _TIME, member=2147483647)
    rename = request(api, "PATCH", f"/api/members/{member}", who="b", space=home, body={"name": "Current"})
    assert rename.status_code == 200, rename.text
    leave = request(api, "POST", f"/api/spaces/{home}/leave", who="b", body={})
    assert leave.status_code == 204

    filtered = {row["id"]: row for row in _list(api, home, query=f"?member_id={member}")["items"]}
    recorded = filtered[activity_id]
    assert recorded["member"] == {"member_id": member, "name": "Current"}
    assert recorded["action"] == "example.update" and recorded["source"] == "app"
    assert recorded["entity_type"] == "example" and recorded["entity_id"] == "51"
    assert recorded["changes"] == {"label": ["before", "after"]}
    assert UUID(recorded["operation_id"]).version == 4
    assert system_id not in filtered
    missing_author, = _list(api, home, query="?member_id=2147483647")["items"]
    assert missing_author["member"] is None and missing_author["source"] == "app"


def test_activity_checks_membership_and_rows_in_one_query(api, migrated_database):
    own = _personal(api)
    foreign = create(api, who="b")["id"]
    _record(migrated_database, foreign, _TIME)
    statements = []

    def capture(_connection, _cursor, statement, _parameters, _context, _many):
        if statement.startswith("SELECT") and "activity_log" in statement:
            statements.append(statement)

    event.listen(migrated_database, "before_cursor_execute", capture)
    try:
        assert _list(api, own) == {"items": [], "next_cursor": None}
        assert len(statements) == 1
        assert "members.account_id" in statements[0]
    finally:
        event.remove(migrated_database, "before_cursor_execute", capture)

    for who, space, status, code in [
        ("a", None, 422, "space_required"),
        ("a", "invalid", 404, "space_not_found"),
        ("a", foreign, 404, "space_not_found"),
        (None, own, 401, "session_invalid"),
        ("x", own, 503, "account_service_unavailable"),
    ]:
        error(request(api, "GET", _PATH, who=who, space=space), status, code)

    join(migrated_database, foreign, 1, "Visitor")
    assert _list(api, foreign)["items"]
    assert request(api, "POST", f"/api/spaces/{foreign}/leave", body={}).status_code == 204
    error(request(api, "GET", _PATH, space=foreign), 404, "space_not_found")


@pytest.mark.parametrize("query", ["limit=0", "limit=101", "limit=x", "member_id=0", "member_id=2147483648"])
def test_activity_query_bounds(api, query):
    space = _personal(api)
    error(request(api, "GET", _PATH + "?" + query, space=space), 422, "validation_error")


@pytest.mark.parametrize("cursor", ["", "a" * 129, "!", "YQ", *[
    urlsafe_b64encode(value.encode()).decode().rstrip("=")
    for value in (
        "2026-12-25T06:30:00|1",
        "2026-12-25T06:30:00.000000+00:00|1",
        "2026-12-25T06:30:00.000000|0",
        "2026-12-25T06:30:00.000000|2147483648",
        "0001-01-01T06:30:00.000000|1",
        "2026-12-25T06:30:00.000000|01",
        "2026-12-25T06:30:00.000000|nan",
    )
]])
def test_activity_rejects_invalid_cursor(api, cursor):
    space = _personal(api)
    error(request(api, "GET", f"{_PATH}?cursor={cursor}", space=space), 422, "activity_cursor_invalid")


def test_activity_default_limit_and_empty_filtered_page(api, migrated_database):
    own = _personal(api)
    for _ in range(51):
        _record(migrated_database, own, _TIME)
    assert len(_list(api, own)["items"]) == 50
    assert len(_list(api, own, query="?limit=100")["items"]) == 51
    assert _list(api, own, query="?member_id=1") == {"items": [], "next_cursor": None}
