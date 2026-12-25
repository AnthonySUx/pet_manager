from io import StringIO
from uuid import uuid4

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, select

from pet_manager.api.models import Base, WriteReceipt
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

    migrate(command.downgrade, "base")
    with database.connect() as connection:
        assert set(inspect(connection).get_table_names()) == {"alembic_version"}
        assert MigrationContext.configure(connection).get_current_heads() == ()


def test_offline_sql(monkeypatch):
    config = alembic_config()
    config.output_buffer = StringIO()
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    command.upgrade(config, "head", sql=True)
    sql = config.output_buffer.getvalue()
    for table in EXPECTED_TABLES:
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
