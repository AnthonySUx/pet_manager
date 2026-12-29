import asyncio
import logging
import os
from contextlib import asynccontextmanager
from http.cookiejar import CookieJar, DefaultCookiePolicy

import httpx
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from sqlalchemy.engine import Engine
from starlette.exceptions import HTTPException
from starlette.concurrency import run_in_threadpool

from pet_manager import __version__
from pet_manager.api import accounts
from pet_manager.api.account_client import AccountService
from pet_manager.api.account_config import AccountConfig
from pet_manager.api.account_sync import AccountSync
from pet_manager.api.activity import router as activity_router
from pet_manager.api.auth import prune_expired_sessions
from pet_manager.api.db import database_engine, load_local_env, require_database_url
from pet_manager.api.errors import (
    APIError,
    api_error_handler,
    http_error_handler,
    request_validation_error_handler,
    sanitized_stack,
    unexpected_error_handler,
)
from pet_manager.api.household_openapi import configure_household_openapi
from pet_manager.api.household_settings import router as household_settings_router
from pet_manager.api.idempotency import prune_receipts
from pet_manager.api.invitations import router as invitations_router
from pet_manager.api.schema_version import check_schema_current
from pet_manager.api.models import utcnow
from pet_manager.api.stock_households import HouseholdClient
from pet_manager.api.spaces import router as spaces_router
from pet_manager.api.trash import purge_trash
from pet_manager.api.trash import router as trash_router

logger = logging.getLogger(__name__)


class _PathOnlyAccessLog(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # Uvicorn passes the request target as the third argument to AccessFormatter.
        if isinstance(record.args, tuple) and len(record.args) == 5:
            address, method, target, version, status = record.args
            record.args = (address, method, target.partition("?")[0], version, status)
        return True


def _prune_expired(engine: Engine, clock=utcnow) -> None:
    for job, args in ((prune_receipts, ()), (purge_trash, ()), (prune_expired_sessions, (clock,))):
        try:
            job(engine, *args)
        except Exception as exc:
            logger.error("Maintenance job %s failed: %s%s", job.__name__, type(exc).__name__, sanitized_stack(exc))


async def _prune_periodically(engine: Engine, stop: asyncio.Event, clock=utcnow) -> None:
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=3600)
        except TimeoutError:
            await run_in_threadpool(_prune_expired, engine, clock)


def create_app(
    *, engine: Engine | None = None, docs_enabled: bool | None = None, clock=utcnow,
    transport: httpx.AsyncBaseTransport | None = None, run_jobs: bool = True,
) -> FastAPI:
    if engine is None:
        load_local_env()
    if docs_enabled is None:
        docs_enabled = os.getenv("API_DOCS_ENABLED", "").strip().lower() == "true"

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        config = AccountConfig.from_env()
        app.state.account_config = config
        app.state.clock = clock
        active_engine = engine if engine is not None else database_engine(require_database_url())
        access_log = logging.getLogger("uvicorn.access")
        path_only = _PathOnlyAccessLog()
        access_log.addFilter(path_only)
        try:
            await run_in_threadpool(check_schema_current, active_engine)
            await run_in_threadpool(_prune_expired, active_engine, clock)
            app.state.engine = active_engine
            # Transport logs can contain upstream headers or reason phrases.
            logging.getLogger("httpx").setLevel(logging.WARNING)
            logging.getLogger("httpcore").setLevel(logging.WARNING)
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(5, connect=2), transport=transport,
                follow_redirects=False,
                trust_env=False,
                cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=())),
            ) as client:
                service = AccountService(client, config.url, config.service_id, config.key)
                app.state.account_service = service
                app.state.stock_households = HouseholdClient(client, config.stock_url, config.stock_key)
                sync = AccountSync(active_engine, service, clock)
                app.state.account_sync = sync
                stop = asyncio.Event()
                tasks = []
                if run_jobs:
                    tasks = [
                        asyncio.create_task(_prune_periodically(active_engine, stop, clock)),
                        asyncio.create_task(sync.hints_forever()),
                        asyncio.create_task(sync.poll_forever(stop)),
                        asyncio.create_task(sync.cleanup_forever(stop)),
                    ]
                try:
                    yield
                finally:
                    stop.set()
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            access_log.removeFilter(path_only)
            if engine is None:
                await run_in_threadpool(active_engine.dispose)

    app = FastAPI(
        title="Pet Manager API",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    app.add_exception_handler(APIError, api_error_handler)
    app.add_exception_handler(HTTPException, http_error_handler)
    app.add_exception_handler(RequestValidationError, request_validation_error_handler)

    @app.middleware("http")
    async def sanitize_unexpected_errors(request, call_next):
        try:
            return await call_next(request)
        except Exception as exc:
            return await unexpected_error_handler(request, exc)

    app.include_router(accounts.router, prefix="/api")
    app.include_router(accounts.internal_router, prefix="/api")
    app.include_router(spaces_router, prefix="/api")
    app.include_router(invitations_router, prefix="/api")
    app.include_router(household_settings_router, prefix="/api")
    app.include_router(activity_router, prefix="/api")
    app.include_router(trash_router, prefix="/api")
    configure_household_openapi(app)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    return app
