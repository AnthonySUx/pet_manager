"""Database configuration and request sessions."""

import os
from collections.abc import Iterator
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Request
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, URL, make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from pet_manager.api.space_scope import SpaceSession

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def load_local_env() -> None:
    load_dotenv(PROJECT_ROOT / ".env")


def require_database_url() -> str:
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError(
            "DATABASE_URL is required. Set it explicitly or configure it in .env."
        )
    return url


def _configure_connection(dbapi_connection, _record, statement: str) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute(statement)
    finally:
        cursor.close()


def database_engine(url: str | URL) -> Engine:
    url = make_url(url)
    options = {}
    if url.get_backend_name() == "mysql":
        options["isolation_level"] = "READ COMMITTED"
    elif url.get_backend_name() == "sqlite" and url.database in (None, "", ":memory:"):
        # An in-memory database belongs to its connection, including across API threads.
        options = {"poolclass": StaticPool, "connect_args": {"check_same_thread": False}}
    engine = create_engine(url, pool_pre_ping=True, hide_parameters=True, **options)
    if engine.dialect.name == "mysql":
        event.listen(engine, "connect", _set_mysql_utc)
    elif engine.dialect.name == "sqlite":
        event.listen(engine, "connect", _enable_sqlite_foreign_keys)
    return engine


def _set_mysql_utc(connection, record) -> None:
    _configure_connection(connection, record, "SET time_zone = '+00:00'")


def _enable_sqlite_foreign_keys(connection, record) -> None:
    _configure_connection(connection, record, "PRAGMA foreign_keys=ON")


def get_session(request: Request) -> Iterator[Session]:
    with SpaceSession(request.app.state.engine, autoflush=False) as db:
        yield db



def begin_write(db: Session) -> None:
    if db.get_bind().dialect.name == "sqlite" and not db.in_transaction():
        # SQLite cannot upgrade a busy read snapshot into a write transaction.
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
