from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import event, insert, inspect, update

from pet_manager.api import account_cleanup as cleanup
from conftest import seed_account, subject
from pet_manager.api.models import Account, ActivityLog, DeletedSubject, HouseholdSettings, Invitation, Member, Space, WriteReceipt
from test_spaces import data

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
    return {row.id: row.deleted_seen_at for row in data(database, Account) if row.state == "deleted"}


def _eligible(database, account_id, seen=None):
    with database.begin() as connection:
        seed_account(connection, account_id, state="deleted",
                     deleted_seen_at=seen or _NOW - _CONFIRM - timedelta(microseconds=1))


def _run(database, accounts, now=_NOW):
    for account_id in accounts:
        cleanup.clean_account(database, account_id, now)


def test_candidate_accounts_follow_local_state_and_age(migrated_database):
    db = migrated_database
    _eligible(db, 1)
    _eligible(db, 2, seen=_NOW - _CONFIRM)
    _eligible(db, 3, seen=_NOW - timedelta(hours=2))
    with db.begin() as connection:
        seed_account(connection, 4, deleted_seen_at=_NOW - timedelta(days=4))
        seed_account(connection, 5, state="deleted")
    assert cleanup.candidates(db, _NOW) == [(1, subject(1))]


def test_confirmed_cleanup_reuses_leave_and_preserves_survivor_data(migrated_database):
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

    _eligible(db, 1)
    _eligible(db, 2)
    _run(db, [1, 2])
    _run(db, [1, 2])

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

    assert {row.name for row in data(db, Member, Member.space_id == household) if row.archived_at} == {
        "Former owner", "Former member",
    }
    assert {row.subject for row in data(db, DeletedSubject)} == {subject(1), subject(2)}


def test_cleanup_failures_can_resume_across_spaces_and_accounts(migrated_database, monkeypatch):
    db = migrated_database
    failed = _space(db, 123456)
    _member(db, failed, 123456, name="Redaction sentinel")
    _member(db, failed, 3)
    next_space = _space(db, 123456)
    _member(db, next_space, 123456)
    next_account = _space(db, 2)
    _member(db, next_account, 2)
    for account in (123456, 2):
        _eligible(db, account)

    original = cleanup._clean_space

    def fail_one(engine, account_id, space_id, cutoff):
        if space_id == failed:
            raise RuntimeError("123456 Redaction sentinel")
        return original(engine, account_id, space_id, cutoff)

    monkeypatch.setattr(cleanup, "_clean_space", fail_one)
    with pytest.raises(RuntimeError):
        _run(db, [123456])
    _run(db, [2])
    assert {row.id for row in data(db, Space)} == {failed, next_space}
    assert set(_observations(db)) == {123456}

    monkeypatch.setattr(cleanup, "_clean_space", original)
    _run(db, [123456])
    assert _observations(db) == {}
    assert len(data(db, ActivityLog, ActivityLog.action == "space.leave")) == 1


def test_receipt_failure_keeps_account_discoverable(migrated_database):
    db = migrated_database
    _space(db, 2, kind="personal")
    _eligible(db, 2)
    receipt = _receipt(db, 2)

    def fail_receipts(_conn, _cursor, statement, _params, _context, _many):
        if statement.startswith("DELETE FROM write_receipts"):
            raise RuntimeError("Cleanup failure")

    event.listen(db, "before_cursor_execute", fail_receipts)
    try:
        with pytest.raises(RuntimeError, match="Cleanup failure"):
            _run(db, [2])
    finally:
        event.remove(db, "before_cursor_execute", fail_receipts)
    assert [row.id for row in data(db, WriteReceipt)] == [receipt]
    assert cleanup.candidates(db, _NOW) == [(2, subject(2))]
    assert not data(db, DeletedSubject)
    _run(db, [2])
    assert not data(db, Space)
    assert not data(db, WriteReceipt)
    assert _observations(db) == {}


def test_cleanup_skips_space_when_confirmation_is_cleared(migrated_database, monkeypatch):
    db = migrated_database
    home = _space(db, 2)
    _member(db, home, 2)
    _eligible(db, 2)
    original = cleanup._clean_space

    def revoke(engine, account_id, space_id, now):
        with db.begin() as connection:
            connection.execute(update(Account).where(Account.id == account_id).values(deleted_seen_at=None))
        return original(engine, account_id, space_id, now)

    monkeypatch.setattr(cleanup, "_clean_space", revoke)
    _run(db, [2])
    assert _observations(db) == {2: None}
    assert [row.id for row in data(db, Space)] == [home]


def test_cleanup_fails_closed_on_foreign_personal_membership(migrated_database):
    db = migrated_database
    personal = _space(db, 2, kind="personal")
    _member(db, personal, 3)
    for account in (2, 3):
        _eligible(db, account)
        with pytest.raises(RuntimeError, match="Inconsistent personal"):
            _run(db, [account])
    assert [row.id for row in data(db, Space)] == [personal]
    assert set(_observations(db)) == {2, 3}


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
    migrate(command.downgrade, "0004")
    assert "missing_accounts" not in inspect(database).get_table_names()
    migrate(command.upgrade, "0005")
    assert "missing_accounts" in inspect(database).get_table_names()
    assert [row.id for row in data(database, Space)] == [home]
    assert [row.id for row in data(database, Member)] == [retained]
    assert [row.space_id for row in data(database, HouseholdSettings)] == [home]


def test_confirmed_invite_only_account_is_removed_without_deleting_household(migrated_database):
    db = migrated_database
    home = _space(db, 1)
    inviter = _member(db, home, 1)
    absent = _invite(db, home, inviter, recipient=2)
    other = _invite(db, home, inviter, recipient=3)
    _eligible(db, 2)
    _eligible(db, 3, seen=_NOW - _CONFIRM + timedelta(microseconds=1))
    _receipt(db, 2)

    _run(db, [2, 3, 4])
    assert {row.id for row in data(db, Account)} == {3}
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
    _eligible(db, 1)

    _run(db, [1])
    household, = data(db, Space, Space.id == home)
    successor, = data(db, Member, Member.id == next_member)
    assert household.remover_account_id == successor.account_id == 2


def test_revoked_confirmation_rolls_back_prepared_receipt_delete(migrated_database, monkeypatch):
    db = migrated_database
    home = _space(db, 2)
    _member(db, home, 2)
    receipt = _receipt(db, 2)
    _eligible(db, 2)

    monkeypatch.setattr(cleanup, "_still_deleted", lambda *_: None)
    _run(db, [2])

    assert cleanup.candidates(db, _NOW) == [(2, subject(2))]
    assert [row.id for row in data(db, WriteReceipt)] == [receipt]
