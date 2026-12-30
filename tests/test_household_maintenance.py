import asyncio
import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError

from conftest import seed_account
from pet_manager.api import auth, main
from pet_manager.api.models import AccountSession
from test_auth import clock as clock


@pytest.mark.parametrize("failed_job", ["prune_receipts", "purge_trash", "prune_expired_sessions"])
def test_startup_runs_all_jobs_even_if_one_fails(app, monkeypatch, caplog, failed_job):
    called = []

    def prune_receipts(engine):
        called.append(("prune_receipts", engine))
        if failed_job == "prune_receipts":
            raise SQLAlchemyError("receipt store unavailable")

    def purge_trash(engine):
        called.append(("purge_trash", engine))
        if failed_job == "purge_trash":
            raise SQLAlchemyError("trash store unavailable")

    def prune_expired_sessions(engine, clock):
        called.append(("prune_expired_sessions", engine))
        if failed_job == "prune_expired_sessions":
            raise SQLAlchemyError("session store unavailable")

    monkeypatch.setattr(main, "prune_expired_sessions", prune_expired_sessions)
    monkeypatch.setattr(main, "prune_receipts", prune_receipts)
    monkeypatch.setattr(main, "purge_trash", purge_trash)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
    assert called == [(name, app.state.engine) for name in ("prune_receipts", "purge_trash", "prune_expired_sessions")]
    assert f"Maintenance job {failed_job} failed: SQLAlchemyError" in caplog.text
    assert re.search(rf"test_household_maintenance\.py:\d+ in {failed_job}\b", caplog.text)
    assert "store unavailable" not in caplog.text
    assert __file__ not in caplog.text


def test_hourly_maintenance_runs_all_jobs_without_waiting(monkeypatch):
    called = []
    engine = object()

    async def check_period():
        stop = asyncio.Event()

        async def elapsed(waiting, *, timeout):
            waiting.close()
            assert timeout == 3600
            raise TimeoutError

        def prune_receipts(active_engine):
            called.append(("prune_receipts", active_engine))

        def purge_trash(active_engine):
            called.append(("purge_trash", active_engine))

        def prune_expired_sessions(active_engine, clock):
            called.append(("prune_expired_sessions", active_engine))

        async def run_jobs(job, active_engine, clock):
            job(active_engine, clock)
            stop.set()

        monkeypatch.setattr(main, "prune_expired_sessions", prune_expired_sessions)
        monkeypatch.setattr(main.asyncio, "wait_for", elapsed)
        monkeypatch.setattr(main, "prune_receipts", prune_receipts)
        monkeypatch.setattr(main, "purge_trash", purge_trash)
        monkeypatch.setattr(main, "run_in_threadpool", run_jobs)
        await main._prune_periodically(engine, stop)

    asyncio.run(check_period())
    assert called == [(name, engine) for name in ("prune_receipts", "purge_trash", "prune_expired_sessions")]


def _seed_sessions(engine, timestamps):
    with engine.begin() as connection:
        seed_account(connection, 1)
        return [
            connection.execute(AccountSession.__table__.insert().values(
                account_id=1, token_hash=auth.token_hash(str(index).zfill(43)), device_name="Phone",
                session_version=1, created_at=timestamp, last_used_at=timestamp,
            )).inserted_primary_key[0]
            for index, timestamp in enumerate(timestamps)
        ]


def test_session_prune_removes_cutoff_and_older_sessions_in_batches(migrated_database, clock, monkeypatch):
    cutoff = clock() - auth.SESSION_LIFETIME
    _, _, keep_id = _seed_sessions(migrated_database, [
        cutoff - timedelta(seconds=1), cutoff, cutoff + timedelta(seconds=1),
    ])
    monkeypatch.setattr(auth, "_PURGE_BATCH_SIZE", 1)
    auth.prune_expired_sessions(migrated_database, clock)
    with migrated_database.connect() as connection:
        assert connection.scalars(select(AccountSession.id)).all() == [keep_id]


def test_session_prune_rechecks_renewal_after_discovery(migrated_database, clock, monkeypatch):
    cutoff = clock() - auth.SESSION_LIFETIME
    renewed_id, expired_id = _seed_sessions(migrated_database, [cutoff, cutoff])
    discover = auth._expired_session_ids
    selected = []

    def renew_after_read(engine, boundary, after_id):
        ids = discover(engine, boundary, after_id)
        if ids:
            selected.extend(ids)
            with engine.begin() as connection:
                connection.execute(update(AccountSession).where(AccountSession.id == renewed_id)
                                   .values(last_used_at=clock()))
        return ids

    monkeypatch.setattr(auth, "_expired_session_ids", renew_after_read)
    auth.prune_expired_sessions(migrated_database, clock)
    assert selected == [renewed_id, expired_id]
    with migrated_database.connect() as connection:
        assert connection.execute(select(AccountSession.id, AccountSession.last_used_at)).all() == [
            (renewed_id, clock()),
        ]
