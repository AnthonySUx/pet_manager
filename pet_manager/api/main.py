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
from pet_manager.api.account_cleanup_job import nightly_account_cleanup, service_key
from pet_manager.api.activity import router as activity_router
from pet_manager.api.auth import AccountService, stock_manager_account_url
from pet_manager.api.confirmation import confirmation_key
from pet_manager.api.db import database_engine, load_local_env, require_database_url
from pet_manager.api.errors import (
    APIError,
    api_error_handler,
    http_error_handler,
    request_validation_error_handler,
    unexpected_error_handler,
)
from pet_manager.api.household_openapi import configure_household_openapi
from pet_manager.api.household_settings import router as household_settings_router
from pet_manager.api.idempotency import prune_receipts
from pet_manager.api.invitations import router as invitations_router
from pet_manager.api.schema_version import check_schema_current
from pet_manager.api.spaces import router as spaces_router
from pet_manager.api.trash import purge_trash
from pet_manager.api.trash import router as trash_router

logger = logging.getLogger(__name__)


def _prune_expired(engine: Engine) -> None:
    for job in (prune_receipts, purge_trash):
        try:
            job(engine)
        except Exception:
            logger.exception("Maintenance job %s failed", job.__name__)


async def _prune_periodically(engine: Engine, stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=3600)
        except TimeoutError:
            await run_in_threadpool(_prune_expired, engine)


def create_app(*, engine: Engine | None = None, docs_enabled: bool | None = None) -> FastAPI:
    if engine is None:
        load_local_env()
    if docs_enabled is None:
        docs_enabled = os.getenv("API_DOCS_ENABLED", "").strip().lower() == "true"

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        endpoint = stock_manager_account_url()
        app.state.confirmation_key = confirmation_key()
        cleanup_key = service_key(app.state.confirmation_key)
        active_engine = engine if engine is not None else database_engine(require_database_url())
        try:
            await run_in_threadpool(check_schema_current, active_engine)
            await run_in_threadpool(_prune_expired, active_engine)
            app.state.engine = active_engine
            # Transport logs can contain upstream headers or reason phrases.
            logging.getLogger("httpx").setLevel(logging.WARNING)
            logging.getLogger("httpcore").setLevel(logging.WARNING)
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(5, connect=2),
                follow_redirects=False,
                trust_env=False,
                cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=())),
            ) as client:
                app.state.account_service = AccountService(client, endpoint)
                stop = asyncio.Event()
                tasks = [asyncio.create_task(_prune_periodically(active_engine, stop))]
                if cleanup_key is not None:
                    tasks.append(asyncio.create_task(
                        nightly_account_cleanup(active_engine, app.state.account_service, cleanup_key, stop),
                    ))
                try:
                    yield
                finally:
                    stop.set()
                    await asyncio.gather(*tasks)
        finally:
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
    app.add_exception_handler(Exception, unexpected_error_handler)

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
