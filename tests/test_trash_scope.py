import pytest
from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.orm import aliased, joinedload, selectinload

from pet_manager.api.models import Space
from pet_manager.api.space_scope import SpaceSession, across_spaces, use_space
from test_trash import NOW, TrashTestGroup, TrashTestRecord, seed_record
from test_trash import trash_table as trash_table


@pytest.fixture
def records(trash_table):
    with trash_table.begin() as connection:
        connection.execute(insert(Space.__table__), [
            {"id": number, "kind": "shared", "name": "Household", "created_by_account_id": 1}
            for number in (1, 2)
        ])
    parent = seed_record(trash_table, 1, "Parent")
    active = seed_record(trash_table, 1, "Active", parent_id=parent)
    deleted = seed_record(trash_table, 1, "Deleted", deleted_at=NOW, parent_id=parent)
    foreign = seed_record(trash_table, 2, "Foreign", parent_id=parent)
    foreign_deleted = seed_record(trash_table, 2, "Foreign deleted", deleted_at=NOW, parent_id=parent)
    return parent, active, deleted, foreign, foreign_deleted


def test_trash_filters_queries_identity_cache_and_relationships(trash_table, records):
    parent, active, deleted, foreign, foreign_deleted = records
    with SpaceSession(trash_table) as db, use_space(db, 1):
        inclusions = {"include_deleted": True}
        removed = db.get(TrashTestRecord, deleted, execution_options=inclusions)
        assert removed.deleted_at == NOW
        assert db.get(TrashTestRecord, deleted) is None
        assert db.get(TrashTestRecord, foreign_deleted, execution_options=inclusions) is None
        assert set(db.scalars(select(TrashTestRecord.id))) == {parent, active}
        assert set(db.scalars(select(TrashTestRecord.id).execution_options(**inclusions))) == {parent, active, deleted}
        assert [row.id for row in db.get(TrashTestRecord, parent).children] == [active]
        alias = aliased(TrashTestRecord)
        assert db.scalars(select(alias.id).where(alias.parent_id == parent)).all() == [active]
        for load in (joinedload, selectinload):
            db.expire_all()
            query = select(TrashTestRecord).where(TrashTestRecord.id == parent).options(load(TrashTestRecord.children))
            assert [row.id for row in db.scalars(query).unique().one().children] == [active]
            db.expire_all()
            included = db.scalars(query.execution_options(**inclusions)).unique().one()
            assert {row.id for row in included.children} == {active, deleted}

    with SpaceSession(trash_table) as db, across_spaces(db):
        assert set(db.scalars(select(TrashTestRecord.id))) == {parent, active, foreign}
        assert db.get(TrashTestRecord, deleted, execution_options=inclusions).id == deleted
        assert db.get(TrashTestRecord, deleted) is None
        assert {row.id for row in db.get(TrashTestRecord, parent).children} == {active, foreign}
        with pytest.raises(RuntimeError, match="mapped ORM"):
            db.execute(select(TrashTestRecord.__table__))
        with pytest.raises(RuntimeError, match="mapped ORM"):
            db.execute(select(TrashTestRecord).from_statement(text("SELECT * FROM test_trash_records")))


def test_trash_filters_bulk_writes_with_or_without_space_bypass(trash_table, records):
    parent, active, deleted, foreign, foreign_deleted = records
    with SpaceSession(trash_table) as db, use_space(db, 1):
        all_records = update(TrashTestRecord).where(TrashTestRecord.parent_id == parent)
        assert db.execute(all_records.values(title="Updated")).rowcount == 1
        bulk = [{"id": record_id, "title": "Bulk"} for record_id in (active, deleted, foreign, foreign_deleted)]
        db.execute(update(TrashTestRecord), bulk)
        assert db.get(TrashTestRecord, active).title == "Bulk"
        assert db.get(TrashTestRecord, deleted, execution_options={"include_deleted": True}).title == "Deleted"
        assert db.execute(delete(TrashTestRecord).where(TrashTestRecord.parent_id == parent)).rowcount == 1
        db.commit()

    with SpaceSession(trash_table) as db, across_spaces(db):
        assert db.execute(all_records.values(title="Unscoped")).rowcount == 1
        db.execute(update(TrashTestRecord), [
            {"id": foreign, "title": "Changed"},
            {"id": foreign_deleted, "title": "Should remain hidden"},
        ])
        assert db.get(TrashTestRecord, foreign).title == "Changed"
        assert db.get(TrashTestRecord, foreign_deleted, execution_options={"include_deleted": True}).title == (
            "Foreign deleted"
        )
        with pytest.raises(RuntimeError, match="bulk trashable"):
            db.bulk_update_mappings(TrashTestRecord, [{"id": deleted, "title": "Legacy"}])
        with pytest.raises(RuntimeError, match="bulk trashable"):
            db.bulk_save_objects([TrashTestRecord(id=deleted, title="Legacy")])
        assert db.execute(delete(TrashTestRecord).where(TrashTestRecord.parent_id == parent)).rowcount == 1
        db.commit()

    with SpaceSession(trash_table) as db, use_space(db, 1):
        command = delete(TrashTestRecord).where(TrashTestRecord.parent_id == parent)
        assert db.execute(command.execution_options(include_deleted=True)).rowcount == 1
        db.commit()
    with SpaceSession(trash_table) as db, across_spaces(db):
        query = select(TrashTestRecord.id).execution_options(include_deleted=True)
        assert set(db.scalars(query)) == {parent, foreign_deleted}


def test_trash_filters_relationships_to_a_nontrashable_model(trash_table, records):
    with trash_table.begin() as connection:
        group = connection.execute(insert(TrashTestGroup.__table__).values(space_id=1)).inserted_primary_key[0]
    active = seed_record(trash_table, 1, "Active child", group_id=group)
    deleted = seed_record(trash_table, 1, "Deleted child", deleted_at=NOW, group_id=group)
    seed_record(trash_table, 2, "Foreign child", group_id=group)
    with SpaceSession(trash_table) as db, use_space(db, 1):
        for loader in (joinedload, selectinload):
            query = select(TrashTestGroup).options(loader(TrashTestGroup.records))
            db.expire_all()
            assert {record.id for record in db.scalars(query).unique().one().records} == {active}
            db.expire_all()
            query = query.execution_options(include_deleted=True)
            assert {record.id for record in db.scalars(query).unique().one().records} == {active, deleted}
        db.expire_all()
        assert {record.id for record in db.get(TrashTestGroup, group).records} == {active}


def test_trash_filters_dml_subqueries_and_nonprimary_orm_sources(trash_table, records):
    seed_record(trash_table, 1, "Deleted row", deleted_at=NOW, deleter=1)
    with SpaceSession(trash_table) as db, across_spaces(db):
        authors = select(TrashTestRecord.deleted_by_member_id)
        change_spaces = update(Space).where(Space.id.in_(authors)).values(name="Changed")
        assert db.execute(change_spaces).rowcount == 0
        assert db.execute(change_spaces.execution_options(include_deleted=True)).rowcount == 1
        with pytest.raises(RuntimeError, match="Trashable write sources"):
            db.execute(update(Space).where(Space.id == TrashTestRecord.space_id).values(name="Unsafe"))
        with pytest.raises(RuntimeError, match="mapped ORM sources"):
            db.execute(update(Space).where(Space.id.in_(select(TrashTestRecord.__table__.c.space_id))))
        with pytest.raises(RuntimeError, match="mapped ORM targets"):
            db.execute(delete(TrashTestRecord.__table__))
        with pytest.raises(RuntimeError, match="mapped ORM sources"):
            query = select(Space, TrashTestRecord).from_statement(text("SELECT * FROM test_trash_records"))
            db.execute(query)
