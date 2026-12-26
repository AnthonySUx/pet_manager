"""Query Stock Manager before staging or running nightly account cleanup."""

import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from hmac import compare_digest

from sqlalchemy.engine import Engine
from starlette.concurrency import run_in_threadpool

from pet_manager.api.account_cleanup import candidate_accounts, clean_confirmed, reconcile_missing
from pet_manager.api.auth import AccountCheckFailed, AccountService
from pet_manager.api.models import utcnow
from pet_manager.api.space_services import MAX_ID

logger = logging.getLogger(__name__)
_BATCH_SIZE = 500
_RUN_HOUR = 19


def service_key(confirmation: bytes) -> bytes | None:
    key = os.getenv("STOCK_MANAGER_SERVICE_KEY", "").strip().encode("utf-8")
    if not key:
        logger.warning("Nightly account cleanup is disabled because STOCK_MANAGER_SERVICE_KEY is empty")
        return None
    if len(key) < 32:
        raise RuntimeError("STOCK_MANAGER_SERVICE_KEY must be at least 32 bytes")
    if compare_digest(key, confirmation):
        raise RuntimeError("Stock Manager service and confirmation keys must be different")
    return key


def _utc(value: datetime) -> datetime:
    if value.utcoffset() is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def next_cleanup_at(now: datetime) -> datetime:
    now = _utc(now)
    target = now.replace(hour=_RUN_HOUR, minute=0, second=0, microsecond=0)
    return target if now < target else target + timedelta(days=1)


async def _fetch_existing(accounts: AccountService, ids: list[int], key: bytes) -> set[int]:
    existing = set()
    for offset in range(0, len(ids), _BATCH_SIZE):
        existing.update(await accounts.existing_accounts(ids[offset:offset + _BATCH_SIZE], key))
    return existing


async def _observe(
    accounts: AccountService, ids: list[int], key: bytes, stop: asyncio.Event,
) -> set[int] | None:
    query = asyncio.create_task(_fetch_existing(accounts, ids, key))
    stopped = asyncio.create_task(stop.wait())
    try:
        await asyncio.wait((query, stopped), return_when=asyncio.FIRST_COMPLETED)
        if stop.is_set():
            return None
        return query.result()
    finally:
        for task in (query, stopped):
            if not task.done():
                task.cancel()
        await asyncio.gather(query, stopped, return_exceptions=True)


async def run_account_cleanup(
    engine: Engine, accounts: AccountService, key: bytes, now: datetime, stop: asyncio.Event,
) -> None:
    if stop.is_set():
        return
    queried = await run_in_threadpool(candidate_accounts, engine)
    if stop.is_set():
        return
    if any(type(value) is not int or not 1 <= value <= MAX_ID for value in queried):
        logger.error("Account cleanup skipped because local account IDs are invalid")
        return
    try:
        existing = await _observe(accounts, sorted(queried), key, stop) if queried else set()
    except AccountCheckFailed as exc:
        logger.warning("Account cleanup check discarded: %s", exc)
        return
    if existing is None or stop.is_set():
        return
    missing = len(queried) - len(existing)
    if queried and (not existing or (missing > 3 and missing * 5 > len(queried))):
        logger.error("Account cleanup safety stop: %d missing of %d queried", missing, len(queried))
        return
    now = _utc(now)
    confirmed = await run_in_threadpool(reconcile_missing, engine, queried, existing, now)
    await clean_confirmed(engine, confirmed, now, stop)


async def nightly_account_cleanup(engine: Engine, accounts: AccountService, key: bytes, stop: asyncio.Event) -> None:
    while not stop.is_set():
        now = _utc(utcnow())
        delay = (next_cleanup_at(now) - now).total_seconds()
        try:
            await asyncio.wait_for(stop.wait(), timeout=delay)
        except TimeoutError:
            try:
                await run_account_cleanup(engine, accounts, key, utcnow(), stop)
            except Exception as exc:
                logger.error("Nightly account cleanup failed: %s", type(exc).__name__)
