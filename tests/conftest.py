import os

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select
from sqlalchemy.engine import make_url

from pet_manager.api import db
from pet_manager.api.main import create_app
from pet_manager.api.models import Base
from pet_manager.api.schema_version import alembic_config


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch):
    monkeypatch.setattr(db, "load_dotenv", lambda *args: False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("API_DOCS_ENABLED", raising=False)
    monkeypatch.delenv("STOCK_MANAGER_SERVICE_KEY", raising=False)
    monkeypatch.setenv("STOCK_MANAGER_URL", "http://stock-manager.test")
    monkeypatch.setenv("STOCK_MANAGER_CONFIRMATION_KEY", "disposable-confirmation-key-for-tests")


def pytest_sessionstart():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        return
    target = make_url(url)
    if target.get_backend_name() != "mysql":
        return
    if not (target.database or "").endswith("_test"):
        pytest.exit(
            "TEST_DATABASE_URL must name a MySQL database ending in _test",
            returncode=pytest.ExitCode.USAGE_ERROR,
        )

    engine = db.database_engine(target)
    try:
        with engine.connect() as connection:
            tables = set(inspect(connection).get_table_names())
            for table in Base.metadata.tables.values():
                if table.name in tables and connection.scalar(select(1).select_from(table).limit(1)):
                    pytest.exit(
                        f"TEST_DATABASE_URL contains data in {table.name}. Use a disposable database.",
                        returncode=pytest.ExitCode.USAGE_ERROR,
                    )
    finally:
        engine.dispose()


@pytest.fixture
def database(request, tmp_path):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        url = f"sqlite:///{tmp_path / 'concurrent.db'}" if getattr(request, "param", None) else "sqlite://"
    engine = db.database_engine(url)
    try:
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
