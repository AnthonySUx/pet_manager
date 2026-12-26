import asyncio

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from pet_manager.api import main


@pytest.mark.parametrize("failed_job", ["prune_receipts", "purge_trash"])
def test_startup_runs_both_jobs_even_if_one_fails(app, monkeypatch, caplog, failed_job):
    called = []

    def prune_receipts(engine):
        called.append(("prune_receipts", engine))
        if failed_job == "prune_receipts":
            raise SQLAlchemyError("receipt store unavailable")

    def purge_trash(engine):
        called.append(("purge_trash", engine))
        if failed_job == "purge_trash":
            raise SQLAlchemyError("trash store unavailable")

    monkeypatch.setattr(main, "prune_receipts", prune_receipts)
    monkeypatch.setattr(main, "purge_trash", purge_trash)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
    assert called == [("prune_receipts", app.state.engine), ("purge_trash", app.state.engine)]
    assert f"Maintenance job {failed_job} failed" in caplog.text


def test_hourly_maintenance_runs_both_jobs_without_waiting(monkeypatch):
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

        async def run_jobs(job, active_engine):
            job(active_engine)
            stop.set()

        monkeypatch.setattr(main.asyncio, "wait_for", elapsed)
        monkeypatch.setattr(main, "prune_receipts", prune_receipts)
        monkeypatch.setattr(main, "purge_trash", purge_trash)
        monkeypatch.setattr(main, "run_in_threadpool", run_jobs)
        await main._prune_periodically(engine, stop)

    asyncio.run(check_period())
    assert called == [("prune_receipts", engine), ("purge_trash", engine)]
