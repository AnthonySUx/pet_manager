import asyncio
from datetime import datetime, timedelta, timezone
from threading import Event
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import delete, event, insert, inspect

from pet_manager.api import account_cleanup as cleanup
from pet_manager.api.models import ActivityLog, HouseholdSettings, Invitation, Member, MissingAccount, Space, WriteReceipt
from test_spaces import api as api
from test_spaces import data, request

_NOW = datetime(2026, 12, 26, 19, 0, 0, 123456)
_CONFIRM = timedelta(hours=20)


def _insert(database, model, **values):
    with database.begin() as connection:
        return connection.execute(insert(model.__table__).values(**values)).inserted_primary_key[0]


def _space(database, owner, *, kind="shared"):
    space_id = _insert(
        database, Space, name="Household", kind=kind, created_by_account_id=owner,
        remover_account_id=owner if kind == "shared" else None,
    )
    _insert(database, HouseholdSettings, space_id=space_id)
    return space_id


def _member(database, space_id, account_id, *, position=0, name="Member", archived=False):
    return _insert(
        database, Member, space_id=space_id, account_id=account_id,
        name=name, color="#007AFF", position=position, joined_at=_NOW,
        archived_at=_NOW if archived else None,
    )


def _invite(database, space_id, issuer, *, recipient=None, digest=None):
    return _insert(
        database, Invitation, space_id=space_id, invited_by_member_id=issuer,
        account_id=recipient, name="Invitee" if recipient is not None else None,
        color="#007AFF" if recipient is not None else None, code_hash=digest,
        expires_at=_NOW + timedelta(days=1) if digest is not None else None,
    )


def _receipt(database, account_id):
    return _insert(
        database, WriteReceipt, id=str(uuid4()), account_id=account_id, request_key=str(uuid4()),
        fingerprint="0" * 64, status_code=204,
    )


def _observations(database):
    return {row.account_id: row.first_missing_at for row in data(database, MissingAccount)}


def _run(database, accounts, now=_NOW):
    async def run():
        await cleanup.clean_confirmed(database, accounts, now, asyncio.Event())

    asyncio.run(run())


def test_candidate_accounts_union_deduplicates_and_uses_only_active_references(migrated_database):
    db = migrated_database
    _space(db, 1, kind="personal")
    home = _space(db, 4)
    issuer = _member(db, home, 1)
    _member(db, home, 2, position=1)
    _member(db, home, None, archived=True)
    _invite(db, home, issuer, recipient=1)
    _invite(db, home, issuer, recipient=3)
    _invite(db, home, issuer, digest="1" * 64)
    _receipt(db, 5)
    assert cleanup.candidate_accounts(db) == {1, 2, 3}


def test_missing_confirmation_needs_twenty_hours_and_resets_when_present(migrated_database):
    db = migrated_database
    home = _space(db, 1)
    _member(db, home, 1)
    _member(db, home, 2, position=1)
    _insert(db, MissingAccount, account_id=3, first_missing_at=_NOW)
    candidates = {1, 2}
    assert cleanup.reconcile_missing(db, candidates, {2}, _NOW.replace(tzinfo=timezone.utc)) == []
    assert _observations(db) == {1: _NOW}
    assert cleanup.reconcile_missing(db, candidates, {2}, _NOW + _CONFIRM - timedelta(microseconds=1)) == []
    assert _observations(db) == {1: _NOW}
    assert cleanup.reconcile_missing(db, candidates, {2}, _NOW + _CONFIRM) == [1]

    assert cleanup.reconcile_missing(db, candidates, candidates, _NOW + _CONFIRM) == []
    assert _observations(db) == {}
    reset = _NOW + timedelta(days=2)
    assert cleanup.reconcile_missing(db, candidates, {2}, reset) == []
    assert _observations(db) == {1: reset}
    assert cleanup.reconcile_missing(db, candidates, {2}, reset + _CONFIRM) == [1]

    with db.begin() as connection:
        connection.execute(delete(Space.__table__).where(Space.id == home))
    assert cleanup.reconcile_missing(db, set(), set(), reset + _CONFIRM) == []
    assert _observations(db) == {}


def test_confirmed_cleanup_reuses_leave_and_preserves_survivor_data(migrated_database, api):
    db = migrated_database
    personal = _space(db, 1, kind="personal")
    _member(db, personal, 1)
    sole = _space(db, 2)
    _member(db, sole, 2)
    gone = _space(db, 1)
    _member(db, gone, 1)
    _member(db, gone, 2, position=1)
    household = _space(db, 1)
    first = _member(db, household, 1, name="Former owner")
    second = _member(db, household, 2, position=1, name="Former member")
    remaining = _member(db, household, 3, position=2, name="Remaining member")
    other = _space(db, 4)
    other_member = _member(db, other, 4)
    _invite(db, household, first, digest="1" * 64)
    _invite(db, household, second, digest="2" * 64)
    live_code = _invite(db, household, remaining, digest="3" * 64)
    _invite(db, other, other_member, recipient=1)
    _invite(db, other, other_member, recipient=2)
    live_direct = _invite(db, household, first, recipient=4)
    _receipt(db, 1)
    _receipt(db, 2)
    kept_receipt = _receipt(db, 3)
    _insert(db, ActivityLog, space_id=household, member_id=first, action="space.rename",
            entity_type="space", entity_id=str(household), changes={}, operation_id=str(uuid4()), source="app")

    candidates = cleanup.candidate_accounts(db)
    assert cleanup.reconcile_missing(db, candidates, {3, 4}, _NOW - timedelta(days=1)) == []
    confirmed = cleanup.reconcile_missing(db, candidates, {3, 4}, _NOW)
    assert confirmed == [1, 2]
    _run(db, confirmed)
    _run(db, confirmed)

    assert {row.id for row in data(db, Space)} == {household, other}
    assert {row.space_id for row in data(db, HouseholdSettings)} == {household, other}
    surviving_household, = data(db, Space, Space.id == household)
    assert surviving_household.remover_account_id == 3
    assert {row.id for row in data(db, Invitation)} == {live_code, live_direct}
    assert {row.id for row in data(db, WriteReceipt)} == {kept_receipt}
    assert _observations(db) == {}
    events = data(db, ActivityLog, ActivityLog.space_id == household)
    assert {(row.member_id, row.action, row.source) for row in events} == {
        (first, "space.rename", "app"), (first, "space.leave", "system"), (second, "space.leave", "system"),
    }
    assert len(events) == 3

    members = request(api, "GET", "/api/members?include_archived=true", who="c", space=household)
    assert members.status_code == 200
    assert {row["name"] for row in members.json() if row["archived"]} == {"Former owner", "Former member"}
    activity = request(api, "GET", "/api/activity", who="c", space=household)
    assert activity.status_code == 200
    assert {row["member"]["name"] for row in activity.json()["items"] if row["source"] == "system"} == {
        "Former owner", "Former member",
    }
    response = request(api, "PATCH", "/api/household-settings", who="c", space=household, body={"day_start_hour": 7})
    assert response.status_code == 200 and response.json()["day_start_hour"] == 7


def test_cleanup_failures_are_redacted_and_retryable_across_spaces_and_accounts(migrated_database, monkeypatch, caplog):
    db = migrated_database
    failed = _space(db, 123456)
    _member(db, failed, 123456, name="Redaction sentinel")
    _member(db, failed, 3)
    next_space = _space(db, 123456)
    _member(db, next_space, 123456)
    next_account = _space(db, 2)
    _member(db, next_account, 2)
    for account in (123456, 2):
        _insert(db, MissingAccount, account_id=account, first_missing_at=_NOW - _CONFIRM)

    original = cleanup._clean_space

    def fail_one(engine, account_id, space_id, cutoff):
        if space_id == failed:
            raise RuntimeError("123456 Redaction sentinel")
        return original(engine, account_id, space_id, cutoff)

    monkeypatch.setattr(cleanup, "_clean_space", fail_one)
    _run(db, [123456, 2])
    assert {row.id for row in data(db, Space)} == {failed}
    assert _observations(db) == {123456: _NOW - _CONFIRM}
    assert "RuntimeError" in caplog.text
    assert "123456" not in caplog.text and "Redaction sentinel" not in caplog.text

    monkeypatch.setattr(cleanup, "_clean_space", original)
    _run(db, [123456])
    assert _observations(db) == {}
    assert cleanup.candidate_accounts(db) == {3}
    assert len(data(db, ActivityLog, ActivityLog.action == "space.leave")) == 1


def test_receipt_failure_keeps_account_discoverable(migrated_database, caplog):
    db = migrated_database
    personal = _space(db, 2, kind="personal")
    _insert(db, MissingAccount, account_id=2, first_missing_at=_NOW - _CONFIRM)
    receipt = _receipt(db, 2)

    def fail_receipts(_conn, _cursor, statement, _params, _context, _many):
        if statement.startswith("DELETE FROM write_receipts"):
            raise RuntimeError("Cleanup failure")

    event.listen(db, "before_cursor_execute", fail_receipts)
    try:
        _run(db, [2])
    finally:
        event.remove(db, "before_cursor_execute", fail_receipts)
    assert [row.id for row in data(db, Space)] == [personal]
    assert [row.id for row in data(db, WriteReceipt)] == [receipt]
    assert cleanup.candidate_accounts(db) == {2}
    assert _observations(db) == {2: _NOW - _CONFIRM}
    assert "preparation failed: RuntimeError" in caplog.text

    _run(db, [2])
    assert not data(db, Space)
    assert not data(db, WriteReceipt)
    assert _observations(db) == {}


def test_cleanup_skips_space_when_confirmation_is_cleared_in_another_run(migrated_database, monkeypatch):
    db = migrated_database
    space_id = _space(db, 2)
    _member(db, space_id, 2)
    _insert(db, MissingAccount, account_id=2, first_missing_at=_NOW - _CONFIRM)
    original = cleanup._prepare_account

    def prepare(engine, account_id, cutoff):
        targets = original(engine, account_id, cutoff)
        cleanup.reconcile_missing(engine, {2}, {2}, _NOW)
        return targets

    monkeypatch.setattr(cleanup, "_prepare_account", prepare)
    _run(db, [2])
    assert cleanup.candidate_accounts(db) == {2}
    assert _observations(db) == {}


def test_cleanup_fails_closed_on_foreign_personal_membership(migrated_database, caplog):
    db = migrated_database
    personal = _space(db, 2, kind="personal")
    _member(db, personal, 3)
    for account in (2, 3):
        _insert(db, MissingAccount, account_id=account, first_missing_at=_NOW - _CONFIRM)
    _run(db, [2, 3])
    assert cleanup.candidate_accounts(db) == {2, 3}
    assert set(_observations(db)) == {2, 3}
    assert caplog.text.count("space failed: RuntimeError") == 2


@pytest.mark.parametrize("database", [True], indirect=True)
def test_stop_waits_only_for_current_space(migrated_database, monkeypatch):
    db = migrated_database
    first = _space(db, 1, kind="personal")
    second = _space(db, 1)
    _member(db, second, 1)
    _insert(db, MissingAccount, account_id=1, first_missing_at=_NOW - _CONFIRM)
    entered, release = Event(), Event()
    original = cleanup._clean_space

    def delay(engine, account_id, space_id, cutoff):
        entered.set()
        assert release.wait(5)
        return original(engine, account_id, space_id, cutoff)

    async def run():
        stop = asyncio.Event()
        clean = asyncio.create_task(cleanup.clean_confirmed(db, [1], _NOW, stop))
        assert await asyncio.to_thread(entered.wait, 5)
        stop.set()
        assert not clean.done()
        release.set()
        await clean

    monkeypatch.setattr(cleanup, "_clean_space", delay)
    asyncio.run(run())
    assert not data(db, Space, Space.id == first)
    assert data(db, Space, Space.id == second)
    assert _observations(db) == {1: _NOW - _CONFIRM}


def test_missing_accounts_migration_round_trip_preserves_existing_data(database, migrate):
    migrate(command.upgrade, "0004")
    home = _space(database, 1)
    retained = _member(database, home, 1)
    migrate(command.upgrade, "0005")
    columns = inspect(database).get_columns("missing_accounts")
    assert {column["name"]: column["nullable"] for column in columns} == {
        "account_id": False, "first_missing_at": False,
    }
    assert inspect(database).get_pk_constraint("missing_accounts")["constrained_columns"] == ["account_id"]
    _insert(database, MissingAccount, account_id=100, first_missing_at=_NOW)
    assert _observations(database) == {100: _NOW}
    migrate(command.downgrade, "0004")
    assert "missing_accounts" not in inspect(database).get_table_names()
    migrate(command.upgrade, "head")
    assert _observations(database) == {}
    assert [row.id for row in data(database, Space)] == [home]
    assert [row.id for row in data(database, Member)] == [retained]
    assert [row.space_id for row in data(database, HouseholdSettings)] == [home]


def test_confirmed_invite_only_account_is_removed_without_deleting_household(migrated_database):
    db = migrated_database
    home = _space(db, 1)
    inviter = _member(db, home, 1)
    absent = _invite(db, home, inviter, recipient=2)
    other = _invite(db, home, inviter, recipient=3)
    _insert(db, MissingAccount, account_id=2, first_missing_at=_NOW - _CONFIRM)
    _insert(db, MissingAccount, account_id=3, first_missing_at=_NOW - _CONFIRM + timedelta(microseconds=1))
    _receipt(db, 2)

    _run(db, [2, 3, 4])
    assert cleanup.candidate_accounts(db) == {1, 3}
    assert not data(db, Invitation, Invitation.id == absent)
    assert [row.id for row in data(db, Invitation)] == [other]
    assert not data(db, WriteReceipt)
    assert set(_observations(db)) == {3}
    assert not data(db, ActivityLog)
    assert [row.id for row in data(db, Space)] == [home]


def test_cleanup_transfers_permissions_to_the_earliest_remaining_member(migrated_database):
    db = migrated_database
    home = _space(db, 1)
    _member(db, home, 1)
    next_member = _member(db, home, 2, position=1)
    _member(db, home, 3, position=2)
    _insert(db, MissingAccount, account_id=1, first_missing_at=_NOW - _CONFIRM)

    _run(db, [1])
    household, = data(db, Space, Space.id == home)
    successor, = data(db, Member, Member.id == next_member)
    assert household.remover_account_id == successor.account_id == 2


def test_revoked_confirmation_rolls_back_prepared_receipt_delete(migrated_database, monkeypatch):
    db = migrated_database
    home = _space(db, 2)
    _member(db, home, 2)
    receipt = _receipt(db, 2)
    _insert(db, MissingAccount, account_id=2, first_missing_at=_NOW - _CONFIRM)

    monkeypatch.setattr(cleanup, "_claim_confirmation", lambda *_: False)
    _run(db, [2])

    assert cleanup.candidate_accounts(db) == {2}
    assert [row.id for row in data(db, WriteReceipt)] == [receipt]
