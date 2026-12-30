from contextlib import contextmanager
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import ForeignKey, String, insert, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from pet_manager.api import space_services as spaces, trash
from pet_manager.api.models import ActivityLog, Space, SpaceScoped
from pet_manager.api.space_scope import SpaceSession, use_space
from pet_manager.api.trash_models import Trashable
from test_spaces import api as api
from test_spaces import create, data, error, join, request

TRASH_TEST_KIND = "test_record"
NOW = datetime(2026, 12, 25, 6, 30, 0, 123456)


class TrashTestBase(DeclarativeBase):
    pass


Space.__table__.to_metadata(TrashTestBase.metadata)


class TrashTestGroup(SpaceScoped, TrashTestBase):
    __tablename__ = "test_trash_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    records: Mapped[list["TrashTestRecord"]] = relationship()


class TrashTestRecord(Trashable, SpaceScoped, TrashTestBase):
    __tablename__ = "test_trash_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(50))
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("test_trash_records.id", ondelete="SET NULL"))
    group_id: Mapped[int | None] = mapped_column(ForeignKey("test_trash_groups.id", ondelete="SET NULL"))
    children: Mapped[list["TrashTestRecord"]] = relationship(back_populates="parent")
    parent: Mapped["TrashTestRecord | None"] = relationship(back_populates="children", remote_side=[id])


@contextmanager
def registered_trash_table(engine):
    tables = [TrashTestGroup.__table__, TrashTestRecord.__table__]
    TrashTestBase.metadata.create_all(engine, tables=tables)
    registry = trash.trash_kinds
    try:
        trash.register_trash_kind(TRASH_TEST_KIND, TrashTestRecord, lambda row: row.title)
        try:
            yield
        finally:
            registry.pop(TRASH_TEST_KIND)
    finally:
        TrashTestBase.metadata.drop_all(engine, tables=tables)


@pytest.fixture
def trash_table(migrated_database, monkeypatch):
    monkeypatch.setattr(trash, "utcnow", lambda: NOW)
    with registered_trash_table(migrated_database):
        yield migrated_database


def seed_record(database, space_id, title, *, deleted_at=None, deleter=None, parent_id=None, group_id=None):
    with database.begin() as connection:
        return connection.execute(insert(TrashTestRecord.__table__).values(
            space_id=space_id, title=title, deleted_at=deleted_at, deleted_by_member_id=deleter,
            parent_id=parent_id, group_id=group_id,
        )).inserted_primary_key[0]


def soft_delete(database, space_id, record_id, account_id):
    with SpaceSession(database) as db:
        spaces.lock_space(db, space_id)
        with use_space(db, space_id):
            record = db.get(TrashTestRecord, record_id)
            actor = spaces.require_member(db, account_id)
            trash.move_to_trash(db, TRASH_TEST_KIND, record, actor)
            db.commit()


def restore(api, space_id, record_id, *, kind=TRASH_TEST_KIND, who="a", key=None):
    return request(api, "POST", f"/api/trash/{kind}/{record_id}/restore", space=space_id, who=who, key=key)


def test_trash_without_registered_kinds(api):
    personal, = request(api, "GET", "/api/spaces").json()
    home = create(api)
    for space_id in (personal["id"], home["id"]):
        response = request(api, "GET", "/api/trash", space=space_id)
        assert (response.status_code, response.json()) == (200, [])
        error(restore(api, space_id, 1), 404, "trash_not_found")
        error(request(api, "GET", "/api/trash", who="b", space=space_id), 404, "space_not_found")
        error(restore(api, space_id, 1, who="b"), 404, "space_not_found")
        for who, code, status in [(None, "session_invalid", 401), ("x", "session_invalid", 401)]:
            error(request(api, "GET", "/api/trash", who=who, space=space_id), status, code)
            error(restore(api, space_id, 1, who=who), status, code)
    error(request(api, "GET", "/api/trash"), 422, "space_required")
    error(restore(api, None, 1), 422, "space_required")


def test_personal_trash_delete_and_restore_record_activity(trash_table, api):
    personal, = request(api, "GET", "/api/spaces").json()
    space_id = personal["id"]
    record_id = seed_record(trash_table, space_id, "Record")
    soft_delete(trash_table, space_id, record_id, 1)
    row, = data(trash_table, TrashTestRecord)
    assert (row.deleted_at, row.deleted_by_member_id) == (NOW, personal["member_id"])
    key = str(uuid4())
    response = restore(api, space_id, record_id, key=key)
    assert (response.status_code, response.content) == (204, b"")
    replay = restore(api, space_id, record_id, key=key)
    assert (replay.status_code, replay.content, replay.headers["Idempotency-Replayed"]) == (204, b"", "true")
    row, = data(trash_table, TrashTestRecord)
    assert (row.deleted_at, row.deleted_by_member_id) == (None, None)
    error(restore(api, space_id, record_id), 404, "trash_not_found")
    assert request(api, "GET", "/api/trash", space=space_id).json() == []
    assert [
        (row.action, row.entity_type, row.entity_id, row.changes, row.member_id)
        for row in sorted(data(trash_table, ActivityLog), key=lambda row: row.id)
    ] == [
        (f"{TRASH_TEST_KIND}.delete", TRASH_TEST_KIND, str(record_id), {"title": "Record"}, personal["member_id"]),
        ("trash.restore", TRASH_TEST_KIND, str(record_id), {"title": "Record"}, personal["member_id"]),
    ]


def test_shared_trash_lists_archived_author_and_stable_ties(trash_table, api):
    home = create(api)
    other = create(api, name="Other")
    space_id = home["id"]
    member_id = join(trash_table, space_id, 2, "Former member")
    owned = seed_record(trash_table, space_id, "From former member")
    soft_delete(trash_table, space_id, owned, 2)
    anonymous = seed_record(trash_table, space_id, "Missing author", deleted_at=NOW, deleter=999)
    older = seed_record(trash_table, space_id, "Older", deleted_at=NOW - timedelta(microseconds=1))
    seed_record(trash_table, space_id, "Live", deleted_at=None)
    seed_record(trash_table, space_id, "Expired", deleted_at=NOW - timedelta(days=30))
    unrelated = seed_record(trash_table, other["id"], "Other space", deleted_at=NOW)
    response = request(api, "POST", f"/api/spaces/{space_id}/leave", who="b", body={})
    assert response.status_code == 204
    response = request(api, "GET", "/api/trash", space=space_id)
    assert response.status_code == 200, response.text
    rows = response.json()
    assert [row["id"] for row in rows] == [anonymous, owned, older]
    assert rows[0]["deleted_by"] is None
    assert rows[1] == {
        "kind": TRASH_TEST_KIND, "id": owned, "title": "From former member",
        "deleted_at": "2026-12-25T06:30:00.123456Z", "purge_at": "2027-01-24T06:30:00.123456Z",
        "deleted_by": {"member_id": member_id, "name": "Former member"},
    }
    error(request(api, "GET", "/api/trash", space=space_id, who="b"), 404, "space_not_found")
    error(restore(api, space_id, owned, who="b"), 404, "space_not_found")
    error(restore(api, space_id, unrelated), 404, "trash_not_found")
    assert [row["id"] for row in request(api, "GET", "/api/trash", space=other["id"]).json()] == [unrelated]


def test_trash_restore_rechecks_membership_and_exact_expiry(trash_table, api):
    space_id = create(api)["id"]
    join(trash_table, space_id, 2, "Temporary member")
    cutoff = NOW - timedelta(days=30)
    fresh = seed_record(trash_table, space_id, "Fresh", deleted_at=cutoff + timedelta(microseconds=1))
    expired = seed_record(trash_table, space_id, "Expired", deleted_at=cutoff)
    key = str(uuid4())
    assert restore(api, space_id, fresh, who="b", key=key).status_code == 204
    assert request(api, "POST", f"/api/spaces/{space_id}/leave", who="b", body={}).status_code == 204
    error(restore(api, space_id, fresh, who="b", key=key), 404, "space_not_found")
    error(restore(api, space_id, expired), 404, "trash_not_found")
    error(restore(api, space_id, expired, kind="unregistered"), 404, "trash_not_found")
    error(restore(api, space_id, "2147483648"), 404, "trash_not_found")
    error(restore(api, space_id, "no-number"), 404, "trash_not_found")
    error(restore(api, space_id, fresh, key="bad-key"), 422, "idempotency_key_invalid")
    trash.purge_trash(trash_table)
    error(restore(api, space_id, expired), 404, "trash_not_found")
    assert data(trash_table, TrashTestRecord, TrashTestRecord.id == expired) == []


def test_purge_batches_keep_going_and_recheck_after_discovery(trash_table, api, monkeypatch, caplog):
    first = create(api)["id"]
    second = create(api, name="Second")["id"]
    third = create(api, name="Third")["id"]
    cutoff = NOW - timedelta(days=30)
    skipped = seed_record(trash_table, first, "Unreachable batch", deleted_at=cutoff)
    expired = seed_record(trash_table, second, "Expire", deleted_at=cutoff - timedelta(microseconds=1))
    rescued = seed_record(trash_table, second, "Restored after selection", deleted_at=cutoff)
    seed_record(trash_table, second, "Another batch", deleted_at=cutoff)
    fresh = seed_record(trash_table, second, "Keep", deleted_at=cutoff + timedelta(microseconds=1))
    seed_record(trash_table, third, "Continue to another space", deleted_at=cutoff)
    original = trash._purge_space
    monkeypatch.setattr(trash, "_PURGE_BATCH_SIZE", 1)

    def purge(engine, model, space_id, ids, boundary):
        if space_id == first:
            raise SQLAlchemyError("Batch unavailable")
        if rescued in ids:
            with SpaceSession(engine) as db:
                spaces.lock_space(db, space_id)
                with use_space(db, space_id):
                    row = db.get(model, rescued, execution_options={"include_deleted": True})
                    row.deleted_at = None
                    db.commit()
        original(engine, model, space_id, ids, boundary)

    monkeypatch.setattr(trash, "_purge_space", purge)
    trash.purge_trash(trash_table)
    assert "Could not purge expired trash" in caplog.text
    assert "SQLAlchemyError" in caplog.text and "in purge" in caplog.text
    assert "Batch unavailable" not in caplog.text
    assert {(row.id, row.deleted_at) for row in data(trash_table, TrashTestRecord)} == {
        (skipped, cutoff), (rescued, None), (fresh, cutoff + timedelta(microseconds=1)),
    }
    assert data(trash_table, TrashTestRecord, TrashTestRecord.id == expired) == []


def test_startup_purges_expired_trash(trash_table, app):
    with trash_table.begin() as connection:
        space_id = connection.execute(insert(Space.__table__).values(
            kind="shared", name="Household", created_by_account_id=1,
        )).inserted_primary_key[0]
    seed_record(trash_table, space_id, "Expired", deleted_at=NOW - timedelta(days=30))
    fresh = seed_record(trash_table, space_id, "Fresh", deleted_at=NOW)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
    with trash_table.connect() as connection:
        assert connection.scalars(select(TrashTestRecord.id)).all() == [fresh]


def test_purge_more_than_one_full_batch_and_continue_after_failed_scan(trash_table, monkeypatch, caplog):
    with trash_table.begin() as connection:
        space_id = connection.execute(insert(Space.__table__).values(
            kind="shared", name="Household", created_by_account_id=1,
        )).inserted_primary_key[0]
        connection.execute(insert(TrashTestRecord.__table__), [
            {"space_id": space_id, "title": "Expired", "deleted_at": NOW - timedelta(days=31)}
            for _ in range(trash._PURGE_BATCH_SIZE + 1)
        ])
    live = seed_record(trash_table, space_id, "Live")
    entry = trash.trash_kinds[TRASH_TEST_KIND]
    monkeypatch.setattr(trash, "trash_kinds", {"failed_kind": entry, TRASH_TEST_KIND: entry})
    original = trash._expired_batch
    calls = []

    def scan(*args):
        calls.append(args[-1])
        if len(calls) == 1:
            raise RuntimeError("Kind unavailable")
        return original(*args)

    monkeypatch.setattr(trash, "_expired_batch", scan)
    trash.purge_trash(trash_table)
    assert "Could not find expired trash for kind failed_kind" in caplog.text
    assert "RuntimeError" in caplog.text and "in scan" in caplog.text
    assert "Kind unavailable" not in caplog.text
    assert len(calls) == 4
    assert [row.id for row in data(trash_table, TrashTestRecord)] == [live]


def test_registry_requires_unique_kind_and_eligible_model(trash_table):
    with pytest.raises(ValueError, match="duplicate trash kind"):
        trash.register_trash_kind(TRASH_TEST_KIND, TrashTestRecord, lambda item: item.title)
    with pytest.raises(TypeError, match="space-scoped trashable"):
        trash.register_trash_kind("nontrashable", TrashTestGroup, lambda item: str(item.id))
