import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from pet_manager.api.db import database_engine, require_database_url
from pet_manager.api.main import create_app


@pytest.mark.parametrize("value", [None, "   "])
def test_database_url_is_required(monkeypatch, value):
    if value is not None:
        monkeypatch.setenv("DATABASE_URL", value)
    with pytest.raises(RuntimeError, match="DATABASE_URL is required"):
        require_database_url()
    with pytest.raises(RuntimeError, match="DATABASE_URL is required"):
        with TestClient(create_app()):
            pytest.fail("API started without DATABASE_URL")


def test_database_url_is_explicit(monkeypatch):
    url = "mysql+pymysql://pet_manager:dummy@127.0.0.1:3308/pet_manager"
    monkeypatch.setenv("DATABASE_URL", url)
    assert require_database_url() == url


def test_connection_defaults(database):
    with database.connect() as connection:
        if database.dialect.name == "mysql":
            assert connection.scalar(text("SELECT @@session.time_zone")) == "+00:00"
        else:
            assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1


def test_startup_rejects_unmigrated_database(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'unmigrated.db'}")
    with pytest.raises(RuntimeError, match="Run `alembic upgrade head`"):
        with TestClient(create_app()):
            pytest.fail("API started with an unmigrated database")


def test_startup_rejects_unknown_revision(migrated_database):
    with migrated_database.begin() as connection:
        head = connection.scalar(text("SELECT version_num FROM alembic_version"))
        connection.execute(text("UPDATE alembic_version SET version_num = 'future'"))
    try:
        with pytest.raises(RuntimeError, match="future.*Run `alembic upgrade head`"):
            with TestClient(create_app(engine=migrated_database)):
                pytest.fail("API started with an unknown revision")
    finally:
        with migrated_database.begin() as connection:
            connection.execute(text("UPDATE alembic_version SET version_num = :head"), {"head": head})


def test_sqlite_foreign_key_setting_applies_to_each_connection(tmp_path):
    engine = database_engine(f"sqlite:///{tmp_path / 'foreign-keys.db'}")
    try:
        with engine.connect() as first, engine.connect() as second:
            assert first.connection.dbapi_connection is not second.connection.dbapi_connection
            for connection in (first, second):
                assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
    finally:
        engine.dispose()
