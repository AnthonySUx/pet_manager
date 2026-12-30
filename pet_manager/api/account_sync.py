"""Serialize remote status observations and apply them in short local transactions."""

import asyncio
import logging
from datetime import timedelta
from functools import partial

from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool

from pet_manager.api import account_cleanup, auth
from pet_manager.api.db import begin_write
from pet_manager.api.errors import APIError, sanitized_stack
from pet_manager.api.models import Account
from pet_manager.api.space_scope import SpaceSession

logger = logging.getLogger(__name__)
BATCH_SIZE = 500
POLL_INTERVAL = 60
_HEALTH_MAX_AGE = timedelta(minutes=10)


def next_cleanup_at(now):
    target = now.replace(hour=19, minute=0, second=0, microsecond=0)
    return target if now <= target else target + timedelta(days=1)


def _batches(items):
    for start in range(0, len(items), BATCH_SIZE):
        yield items[start:start + BATCH_SIZE]


class AccountSync:
    def __init__(self, engine, service, clock, *, queue_size=256):
        self.engine = engine
        self.service = service
        self.clock = clock
        self.started = clock()
        self.last_success = None
        self._queue = asyncio.Queue(maxsize=queue_size)
        self._pending = set()
        self._serial = asyncio.Lock()
        self._lower = set()

    def enqueue(self, subject):
        if subject in self._pending:
            return
        try:
            self._queue.put_nowait(subject)
        except asyncio.QueueFull:
            logger.warning("Account status queue is full")
        else:
            self._pending.add(subject)

    def healthy(self):
        return self.clock() - (self.last_success or self.started) <= _HEALTH_MAX_AGE

    def _read(self, subject=None):
        statement = select(Account.id, Account.subject).order_by(Account.id)
        if subject is not None:
            statement = statement.where(Account.subject == subject)
        with SpaceSession(self.engine) as db:
            return [(row.id, row.subject) for row in db.execute(statement)]

    def _apply(self, account_id, subject, status):
        with SpaceSession(self.engine) as db:
            begin_write(db)
            account = auth.lock_account(db, account_id)
            if account is None or account.subject != subject:
                self._lower.discard(account_id)
                return
            lower = False
            if status.state == "deleted":
                account.state = "deleted"
                if account.deleted_seen_at is None:
                    account.deleted_seen_at = self.clock()
            elif status.state == "unknown":
                logger.warning("Account service did not recognize local account %d", account_id)
            elif account.state == "deleted":
                account.deleted_seen_at = None
                logger.error("Account service returned active for deleted local account %d", account_id)
            elif status.session_version < account.session_version:
                lower = True
                if account_id in self._lower:
                    logger.error("Account service version regressed twice for local account %d", account_id)
            elif status.session_version > account.session_version:
                account.session_version = status.session_version
            db.commit()
            if lower:
                self._lower.add(account_id)
            else:
                self._lower.discard(account_id)

    async def _fetch_and_apply(self, batch):
        statuses = await self.service.status([subject for _, subject in batch])
        for account_id, subject in batch:
            await run_in_threadpool(self._apply, account_id, subject, statuses[subject])

    async def process_hint(self):
        subject = await self._queue.get()
        self._pending.remove(subject)
        try:
            async with self._serial:
                rows = await run_in_threadpool(self._read, subject)
                if rows:
                    await self._fetch_and_apply(rows)
        except Exception as exc:
            logger.warning("Account status hint failed: %s%s", type(exc).__name__, sanitized_stack(exc))
        finally:
            self._queue.task_done()

    async def hints_forever(self):
        while True:
            await self.process_hint()

    async def poll_once(self):
        try:
            async with self._serial:
                rows = await run_in_threadpool(self._read)
                if rows:
                    failed = False
                    for batch in _batches(rows):
                        try:
                            await self._fetch_and_apply(batch)
                        except APIError as exc:
                            failed = True
                            logger.warning("Account status batch discarded: %s%s",
                                           type(exc).__name__, sanitized_stack(exc))
                    if failed:
                        return
                else:
                    await self.service.check_config()
                self.last_success = self.clock()
        except Exception as exc:
            logger.warning("Account sync failed: %s%s", type(exc).__name__, sanitized_stack(exc))

    async def poll_forever(self, stop):
        while not stop.is_set():
            await self.poll_once()
            try:
                await asyncio.wait_for(stop.wait(), timeout=POLL_INTERVAL)
            except TimeoutError:
                pass

    def _count_accounts(self):
        with SpaceSession(self.engine) as db:
            return db.scalar(select(func.count()).select_from(Account))

    async def cleanup_once(self):
        async with self._serial:
            now = self.clock()
            candidates = await run_in_threadpool(account_cleanup.candidates, self.engine, now)
            total = await run_in_threadpool(self._count_accounts)
            confirmed = []
            for batch in _batches(candidates):
                try:
                    statuses = await self.service.status([subject for _, subject in batch])
                except APIError as exc:
                    logger.warning("Account cleanup status batch discarded: %s%s",
                                   type(exc).__name__, sanitized_stack(exc))
                    return
                for account_id, subject in batch:
                    status = statuses[subject]
                    if status.state == "deleted":
                        confirmed.append(account_id)
                    elif status.state == "active":
                        await run_in_threadpool(self._apply, account_id, subject, status)
            if len(confirmed) > 3 and len(confirmed) * 5 > total:
                logger.error("Account cleanup safety stop: %d confirmations for %d local accounts", len(confirmed), total)
                return
            for account_id in confirmed:
                try:
                    action = partial(account_cleanup.clean_account, self.engine, account_id, now)
                    await run_in_threadpool(action)
                    self._lower.discard(account_id)
                except Exception as exc:
                    logger.error("Account cleanup failed for local account %d: %s%s",
                                 account_id, type(exc).__name__, sanitized_stack(exc))

    async def cleanup_forever(self, stop):
        previous = None
        while not stop.is_set():
            now = self.clock()
            target = next_cleanup_at(now)
            if target == previous:
                target += timedelta(days=1)
            try:
                await asyncio.wait_for(stop.wait(), timeout=(target - now).total_seconds())
            except TimeoutError:
                if not stop.is_set():
                    previous = target
                    try:
                        await self.cleanup_once()
                    except Exception as exc:
                        logger.error("Nightly account cleanup failed: %s%s", type(exc).__name__, sanitized_stack(exc))
