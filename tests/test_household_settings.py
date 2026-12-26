from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import insert, inspect, text, update

from pet_manager.api.models import ActivityLog, HouseholdSettings, Space, WriteReceipt
from test_spaces import api as api
from test_spaces import create, data, error, join, request

PATH = "/api/household-settings"
DEFAULTS = {
    "timezone": None,
    "day_start_hour": 4,
    "toppers_count_as_treats": True,
    "use_bowl_tare": False,
    "design_parameters": {
        "freezer_limit_days": 3,
        "thawed_limit_hours": 24,
        "leftover_reminder_minutes": 15,
        "unrecorded_meal_reminder_minutes": 60,
        "medicine_low_stock_days": 7,
        "due_date_reminder_days": [7, 1],
        "follow_up_reminder_days": 1,
        "vomit_link_hours": 3,
    },
}


def test_personal_settings_defaults_patch_and_activity(api, migrated_database):
    personal, = request(api, "GET", "/api/spaces").json()
    space_id = personal["id"]
    response = request(api, "GET", PATH, space=space_id)
    assert response.status_code == 200
    assert response.json() == DEFAULTS

    changes = {
        "timezone": "Asia/Tokyo",
        "day_start_hour": 5,
        "use_bowl_tare": True,
        "design_parameters": {"freezer_limit_days": 5, "due_date_reminder_days": [14, 0]},
    }
    patched = request(api, "PATCH", PATH, space=space_id, body=changes)
    expected = DEFAULTS | changes
    expected["design_parameters"] = DEFAULTS["design_parameters"] | changes["design_parameters"]
    assert patched.status_code == 200
    assert patched.json() == expected
    assert request(api, "GET", PATH, space=space_id).json() == expected

    stored, = data(migrated_database, HouseholdSettings, HouseholdSettings.space_id == space_id)
    assert stored["design_parameters"] == changes["design_parameters"]
    change, = data(migrated_database, ActivityLog, ActivityLog.space_id == space_id)
    assert change["member_id"] == personal["member_id"]
    assert change["action"] == "settings.update"
    assert change["entity_type"] == "settings"
    assert change["entity_id"] == str(space_id)
    assert change["changes"] == {
        "timezone": [None, "Asia/Tokyo"],
        "day_start_hour": [4, 5],
        "use_bowl_tare": [False, True],
        "design_parameters": {"freezer_limit_days": [3, 5], "due_date_reminder_days": [[7, 1], [14, 0]]},
    }
    assert request(api, "PATCH", PATH, space=space_id, body=changes).json() == expected
    assert len(data(migrated_database, ActivityLog, ActivityLog.space_id == space_id)) == 1

    response = request(api, "PATCH", PATH, space=space_id, body={
        "toppers_count_as_treats": False,
        "design_parameters": {"freezer_limit_days": 3},
    })
    assert response.status_code == 200
    assert not response.json()["toppers_count_as_treats"]
    assert response.json()["design_parameters"] == DEFAULTS["design_parameters"] | {"due_date_reminder_days": [14, 0]}
    stored, = data(migrated_database, HouseholdSettings, HouseholdSettings.space_id == space_id)
    assert stored["design_parameters"] == {"due_date_reminder_days": [14, 0]}
    assert request(api, "PATCH", PATH, space=space_id, body={
        "design_parameters": {"due_date_reminder_days": [7, 1]},
    }).json()["design_parameters"] == DEFAULTS["design_parameters"]
    stored, = data(migrated_database, HouseholdSettings, HouseholdSettings.space_id == space_id)
    assert stored["design_parameters"] is None


def test_settings_validation_errors_leave_settings_and_activity_alone(api, migrated_database):
    space_id = create(api)["id"]
    for body in [
        None, {}, {"extra": 1}, {"timezone": None}, {"timezone": 12},
        {"day_start_hour": None}, {"day_start_hour": True}, {"day_start_hour": "5"},
        {"day_start_hour": 5.0}, {"day_start_hour": -1}, {"day_start_hour": 24},
        {"toppers_count_as_treats": None}, {"toppers_count_as_treats": 1},
        {"use_bowl_tare": None}, {"use_bowl_tare": "true"},
        {"design_parameters": None}, {"design_parameters": {}}, {"design_parameters": {"extra": 1}},
        {"design_parameters": {"freezer_limit_days": 91}}, {"design_parameters": {"thawed_limit_hours": 0}},
        {"design_parameters": {"leftover_reminder_minutes": 241}},
        {"design_parameters": {"unrecorded_meal_reminder_minutes": 14}},
        {"design_parameters": {"medicine_low_stock_days": 61}},
        {"design_parameters": {"follow_up_reminder_days": -1}},
        {"design_parameters": {"vomit_link_hours": 25}},
        {"design_parameters": {"due_date_reminder_days": [7, 7]}},
        {"design_parameters": {"due_date_reminder_days": [True]}},
        {"design_parameters": {"due_date_reminder_days": ["7"]}},
        {"design_parameters": {"due_date_reminder_days": []}},
        {"design_parameters": {"due_date_reminder_days": [0, 1, 2, 3, 4, 5]}},
        {"design_parameters": {"due_date_reminder_days": [61]}},
    ]:
        error(request(api, "PATCH", PATH, space=space_id, body=body), 422, "validation_error")

    for bad_timezone in ["Etc/NotATimezone", "asia/tokyo", ""]:
        error(request(api, "PATCH", PATH, space=space_id, body={"timezone": bad_timezone}), 422, "timezone_invalid")

    assert request(api, "GET", PATH, space=space_id).json() == DEFAULTS
    assert not data(migrated_database, ActivityLog, ActivityLog.action == "settings.update")


def test_settings_space_isolation_and_receipts(api, migrated_database):
    home = create(api, timezone="America/New_York")
    home_id = home["id"]
    other_id = create(api, who="c")["id"]
    key = str(uuid4())
    patch = {"day_start_hour": 8}
    for method in ("GET", "PATCH"):
        body = patch if method == "PATCH" else None
        for who, space, status, code in [
            ("a", None, 422, "space_required"),
            ("a", -1, 404, "space_not_found"),
            ("a", 2_147_483_648, 404, "space_not_found"),
            ("a", other_id, 404, "space_not_found"),
            ("b", home_id, 404, "space_not_found"),
            (None, home_id, 401, "session_invalid"),
            ("x", home_id, 503, "account_service_unavailable"),
        ]:
            error(request(api, method, PATH, who=who, space=space, body=body), status, code)

    join(migrated_database, home_id, 2, "Another member")
    original = request(api, "PATCH", PATH, who="b", space=home_id, key=key, body=patch)
    assert original.status_code == 200
    assert original.json() == DEFAULTS | {"day_start_hour": 8, "timezone": "America/New_York"}
    replay = request(api, "PATCH", PATH, who="b", space=home_id, key=key, body=patch)
    assert replay.status_code == 200
    assert replay.json() == original.json()
    assert replay.headers["Idempotency-Replayed"] == "true"
    error(request(api, "PATCH", PATH, who="b", space=home_id, key=key, body={"day_start_hour": 9}),
          422, "idempotency_key_reused")
    error(request(api, "PATCH", PATH, who="b", space=home_id, key="not-a-key", body=patch), 422, "idempotency_key_invalid")

    with migrated_database.begin() as connection:
        connection.execute(update(WriteReceipt).where(WriteReceipt.request_key == key).values(status_code=None))
    error(request(api, "PATCH", PATH, who="b", space=home_id, key=key, body=patch),
          409, "request_already_applied")
    assert request(api, "POST", f"/api/spaces/{home_id}/leave", who="b", body={}).status_code == 204
    error(request(api, "PATCH", PATH, who="b", space=home_id, key=key, body=patch), 404, "space_not_found")
    error(request(api, "GET", PATH, who="b", space=home_id), 404, "space_not_found")
    assert request(api, "GET", PATH, who="c", space=other_id).json() == DEFAULTS
    assert len(data(migrated_database, ActivityLog, ActivityLog.action == "settings.update")) == 1


@pytest.mark.parametrize("database", [True], indirect=True)
def test_concurrent_settings_patches_merge_disjoint_values(api, migrated_database):
    home_id = create(api)["id"]
    join(migrated_database, home_id, 2, "Another member")
    barrier = Barrier(2, timeout=5)

    def patch(who, body):
        barrier.wait()
        return request(api, "PATCH", PATH, who=who, space=home_id, body=body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(patch, "a", {"design_parameters": {"freezer_limit_days": 10}})
        second = pool.submit(patch, "b", {"design_parameters": {"thawed_limit_hours": 40}})
        assert first.result().status_code == second.result().status_code == 200

    assert request(api, "GET", PATH, space=home_id).json()["design_parameters"] == (
        DEFAULTS["design_parameters"] | {"freezer_limit_days": 10, "thawed_limit_hours": 40}
    )
    rows = data(migrated_database, ActivityLog, ActivityLog.action == "settings.update")
    assert {next(iter(row["changes"]["design_parameters"])) for row in rows} == {"freezer_limit_days", "thawed_limit_hours"}


def test_household_settings_migration_defaults_and_retains_old_data(database, migrate):
    migrate(command.upgrade, "0003")
    with database.begin() as connection:
        result = connection.execute(insert(Space).values(
            kind="personal", name="Space", created_by_account_id=1,
        ))
        space_id, = result.inserted_primary_key
        connection.execute(text(
            "INSERT INTO household_settings (space_id, timezone) VALUES (:space_id, :timezone)",
        ), {"space_id": space_id, "timezone": "Asia/Tokyo"})

    def check_defaults():
        row, = data(database, HouseholdSettings)
        assert row == {
            "space_id": space_id, "timezone": "Asia/Tokyo", "day_start_hour": 4,
            "toppers_count_as_treats": True, "use_bowl_tare": False, "design_parameters": None,
        }

    migrate(command.upgrade, "0004")
    check_defaults()
    with database.begin() as connection:
        connection.execute(update(HouseholdSettings).values(day_start_hour=9, design_parameters={"freezer_limit_days": 6}))

    migrate(command.downgrade, "0003")
    assert {column["name"] for column in inspect(database).get_columns("household_settings")} == {"space_id", "timezone"}
    migrate(command.upgrade, "0004")
    check_defaults()
