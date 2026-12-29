import os
from datetime import datetime
from uuid import UUID

import httpx

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select
from sqlalchemy.engine import make_url

from pet_manager.api import db
from pet_manager.api.main import create_app
from pet_manager.api.models import Account, Base
from pet_manager.api.schema_version import alembic_config


SERVICE_ID = str(UUID(int=860))
ACCOUNT_KEY = "account-test-service-secret-with-length"
NOTIFY_KEYS = ("account-test-notification-key-original", "account-test-notification-key-replacement")
INVITE_KEY = "invite-test-secret-only-for-unit-tests"
STOCK_KEY = "stock-import-service-secret-for-tests"


def subject(number):
    return str(UUID(int=number))


def seed_account(connection, number, **fields):
    connection.execute(Account.__table__.insert().values(
        {"id": number, "subject": subject(number), "created_at": datetime(2026, 1, 1), **fields},
    ))


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch):
    monkeypatch.setattr(db, "load_dotenv", lambda *args: False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("API_DOCS_ENABLED", raising=False)
    for name, value in {
        "ACCOUNT_SERVICE_URL": "https://account.test",
        "ACCOUNT_SERVICE_ID": SERVICE_ID,
        "ACCOUNT_SERVICE_KEY": ACCOUNT_KEY,
        "ACCOUNT_NOTIFY_KEYS": ",".join(NOTIFY_KEYS),
        "INVITE_CODE_SECRET": INVITE_KEY,
        "STOCK_MANAGER_URL": "https://stock-manager.test",
        "STOCK_MANAGER_SERVICE_KEY": STOCK_KEY,
    }.items():
        monkeypatch.setenv(name, value)

    async def deny_network(self, request):
        raise httpx.ConnectError("External transport disabled in tests")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", deny_network)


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
        url = f"sqlite:///{tmp_path / 'test.db'}"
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
    if database.dialect.name == "mysql":
        with database.begin() as connection:
            tables = set(inspect(connection).get_table_names())
            for table in reversed(Base.metadata.sorted_tables):
                if table.name in tables:
                    connection.execute(table.delete())
        run(command.downgrade, "base")


@pytest.fixture
def migrated_database(database, migrate):
    migrate(command.upgrade, "head")
    return database


@pytest.fixture
def app(migrated_database):
    return create_app(engine=migrated_database, run_jobs=False)


@pytest.fixture
def client(app):
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client
