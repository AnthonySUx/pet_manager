import os

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import func, inspect, select

from pet_manager.api import db
from pet_manager.api.main import create_app
from pet_manager.api.models import WriteReceipt
from pet_manager.api.schema_version import alembic_config


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch):
    monkeypatch.setattr(db, "load_dotenv", lambda *args: False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("API_DOCS_ENABLED", raising=False)


@pytest.fixture
def database(request, tmp_path):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        url = f"sqlite:///{tmp_path / 'concurrent.db'}" if getattr(request, "param", None) else "sqlite://"
    engine = db.database_engine(url)
    try:
        if engine.dialect.name == "mysql":
            # The CI migration may have created an empty receipt table already.
            tables = set(inspect(engine).get_table_names())
            assert tables <= {"alembic_version", "write_receipts"}, "Use a disposable test database"
            if "write_receipts" in tables:
                with engine.connect() as connection:
                    assert connection.scalar(select(func.count()).select_from(WriteReceipt)) == 0
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def migrate(database):
    def run(operation, target):
        config = alembic_config()
        with database.begin() as connection:
            config.attributes["connection"] = connection
            operation(config, target)

    yield run
    run(command.downgrade, "base")


@pytest.fixture
def migrated_database(database, migrate):
    migrate(command.upgrade, "head")
    return database


@pytest.fixture
def app(migrated_database):
    return create_app(engine=migrated_database)


@pytest.fixture
def client(app):
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client
