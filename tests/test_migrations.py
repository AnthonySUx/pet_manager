from io import StringIO
from sqlite3 import SQLITE_CONSTRAINT_CHECK
from uuid import uuid4

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import MetaData, Table, inspect, select
from sqlalchemy.exc import DBAPIError

from pet_manager.api.models import Base, Space, WriteReceipt, utcnow
from pet_manager.api.schema_version import alembic_config


EXPECTED_TABLES = {table.name for table in Base.metadata.tables.values()} | {"alembic_version"}


def test_single_head():
    assert len(ScriptDirectory.from_config(alembic_config()).get_heads()) == 1


def test_migration_round_trip(database, migrate):
    migrate(command.downgrade, "base")
    assert set(inspect(database).get_table_names()) <= {"alembic_version"}

    migrate(command.upgrade, "head")
    inspector = inspect(database)
    assert set(inspector.get_table_names()) == EXPECTED_TABLES
    assert inspector.get_pk_constraint("write_receipts")["constrained_columns"] == ["id"]
    assert inspector.get_foreign_keys("write_receipts") == []
    unique = inspector.get_unique_constraints("write_receipts")
    assert [(item["name"], item["column_names"]) for item in unique] == [
        ("uq_write_receipts_account_key", ["account_id", "request_key"]),
    ]

    table = WriteReceipt.__table__
    with database.begin() as connection:
        context = MigrationContext.configure(connection, opts={"compare_server_default": True})
        assert compare_metadata(context, Base.metadata) == []
        head = ScriptDirectory.from_config(alembic_config()).get_current_head()
        assert context.get_current_heads() == (head,)
        connection.execute(table.insert().values(
            id=str(uuid4()), account_id=1, request_key=str(uuid4()), fingerprint="0" * 64,
        ))
        before = connection.execute(select(table)).one()

    migrate(command.upgrade, "head")
    with database.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_server_default": True})
        assert compare_metadata(context, Base.metadata) == []
        assert context.get_current_heads() == (head,)
        assert connection.execute(select(table)).one() == before

    with database.begin() as connection:
        connection.execute(table.delete())
    migrate(command.downgrade, "base")
    with database.connect() as connection:
        assert set(inspect(connection).get_table_names()) == {"alembic_version"}
        assert MigrationContext.configure(connection).get_current_heads() == ()


def test_offline_sql(monkeypatch):
    config = alembic_config()
    config.output_buffer = StringIO()
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    command.upgrade(config, "0005", sql=True)
    sql = config.output_buffer.getvalue()
    for table in EXPECTED_TABLES - {"accounts", "account_sessions", "deleted_subjects"}:
        assert f"CREATE TABLE {table} " in sql


def test_online_migration_uses_explicit_url(tmp_path, monkeypatch):
    from pet_manager.api.db import database_engine
    from pet_manager.api.schema_version import check_schema_current

    url = f"sqlite:///{tmp_path / 'cli.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    command.upgrade(alembic_config(), "head")
    engine = database_engine(url)
    try:
        check_schema_current(engine)
        assert set(inspect(engine).get_table_names()) == EXPECTED_TABLES
    finally:
        engine.dispose()


def test_invitation_migration_preserves_existing_household_data(database, migrate):
    migrate(command.upgrade, "0002")

    def snapshot(tables):
        with database.connect() as connection:
            return [connection.execute(select(table)).all() for table in tables]

    with database.begin() as connection:
        previous = MetaData()
        names = ["spaces", "members", "household_settings", "activity_log"]
        tables = [Table(name, previous, autoload_with=connection) for name in names]
        spaces, members, settings, activity = tables
        connection.execute(spaces.insert(), {
            "id": 31, "kind": "personal", "name": "Existing", "created_by_account_id": 1,
        })
        connection.execute(members.insert(), {
            "id": 31, "space_id": 31, "account_id": 1, "name": "Existing", "color": "#007AFF",
            "position": 0, "joined_at": utcnow(),
        })
        connection.execute(settings.insert(), {"space_id": 31, "timezone": "Asia/Tokyo"})
        connection.execute(activity.insert(), {
            "space_id": 31, "member_id": 31, "action": "member.update", "entity_type": "member",
            "entity_id": "31", "changes": {}, "operation_id": str(uuid4()), "source": "app", "occurred_at": utcnow(),
        })
    existing = snapshot(tables)
    migrate(command.upgrade, "0005")
    assert snapshot(tables) == existing
    with database.begin() as connection, pytest.raises(DBAPIError) as rejected:
        connection.execute(Space.__table__.update().where(Space.id == 31).values(source_space_id=57))
    original = rejected.value.orig
    if database.dialect.name == "mysql":
        assert original.args[0] == 3819
    else:
        assert original.sqlite_errorcode == SQLITE_CONSTRAINT_CHECK
    migrate(command.downgrade, "0002")
    assert snapshot(tables) == existing
    assert "source_space_id" not in {column["name"] for column in inspect(database).get_columns("spaces")}



@pytest.mark.parametrize("table,payload", [
    ("spaces", {"kind": "shared", "name": "Retain", "created_by_account_id": 1}),
    ("write_receipts", {"id": str(uuid4()), "account_id": 9, "request_key": str(uuid4()), "fingerprint": "f" * 64, "created_at": utcnow()}),
])
def test_local_account_migration_refuses_existing_data_before_ddl(database, migrate, table, payload):
    migrate(command.upgrade, "0005")
    with database.begin() as connection:
        target = Table(table, MetaData(), autoload_with=connection)
        connection.execute(target.insert().values(**payload))
        before = connection.execute(select(target)).all()
    with pytest.raises(RuntimeError, match="requires an empty database"):
        migrate(command.upgrade, "head")
    assert "accounts" not in inspect(database).get_table_names()
    assert "missing_accounts" in inspect(database).get_table_names()
    with database.begin() as connection:
        assert connection.execute(select(target)).all() == before
        connection.execute(target.delete())


def test_local_account_migration_refuses_offline_sql(monkeypatch):
    config = alembic_config()
    config.output_buffer = StringIO()
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    with pytest.raises(RuntimeError, match="live empty-database check"):
        command.upgrade(config, "0005:0006", sql=True)
