"""Reconcile absent accounts and remove their data in space-locked transactions."""

import logging
from asyncio import Event
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select, union, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Engine
from starlette.concurrency import run_in_threadpool

from pet_manager.api import space_services as spaces
from pet_manager.api.errors import APIError
from pet_manager.api.invite_services import delete_recipient_invite
from pet_manager.api.models import Invitation, Member, MissingAccount, Space, WriteReceipt
from pet_manager.api.space_scope import SpaceSession, across_spaces, use_space

logger = logging.getLogger(__name__)
_CONFIRM_AFTER = timedelta(hours=20)


def _naive_utc(now: datetime) -> datetime:
    return now.astimezone(timezone.utc).replace(tzinfo=None) if now.utcoffset() is not None else now


def _candidates(db: SpaceSession) -> set[int]:
    statement = union(
        select(Member.account_id).where(Member.archived_at.is_(None), Member.account_id.is_not(None)),
        select(Invitation.account_id).where(Invitation.account_id.is_not(None)),
        select(Space.personal_owner_id).where(Space.personal_owner_id.is_not(None)),
    )
    with across_spaces(db):
        return set(db.scalars(statement))


def candidate_accounts(engine: Engine) -> set[int]:
    with SpaceSession(engine) as db:
        return _candidates(db)


def reconcile_missing(engine: Engine, queried: set[int], existing: set[int], now: datetime) -> list[int]:
    """Apply one complete, validated Stock Manager observation."""
    now = _naive_utc(now)
    with SpaceSession(engine) as db, db.begin():
        candidates = _candidates(db)
        missing = (queried - existing) & candidates
        recorded = set(db.scalars(select(MissingAccount.account_id)))
        cleared = (recorded & existing) | (recorded - candidates)

        # Competing runs take waiting-row locks in one order and preserve the first observation.
        for account_id in sorted(missing | cleared):
            if account_id in missing:
                values = {"account_id": account_id, "first_missing_at": now}
                if engine.dialect.name == "mysql":
                    insert = mysql_insert(MissingAccount).values(**values).on_duplicate_key_update(
                        first_missing_at=MissingAccount.first_missing_at,
                    )
                else:
                    insert = sqlite_insert(MissingAccount).values(**values).on_conflict_do_nothing()
                db.execute(insert)
            else:
                db.execute(delete(MissingAccount).where(MissingAccount.account_id == account_id))

        cutoff = now - _CONFIRM_AFTER
        return [
            account_id for account_id in db.scalars(
                select(MissingAccount.account_id).where(MissingAccount.first_missing_at <= cutoff)
                .order_by(MissingAccount.account_id),
            ) if account_id in missing
        ]


def _related_spaces(db: SpaceSession, account_id: int) -> list[int]:
    statement = union(
        select(Member.space_id).where(Member.account_id == account_id, Member.archived_at.is_(None)),
        select(Invitation.space_id).where(Invitation.account_id == account_id),
        select(Space.id).where(Space.personal_owner_id == account_id),
    )
    with across_spaces(db):
        return sorted(db.scalars(statement))


def _claim_confirmation(db: SpaceSession, account_id: int, cutoff: datetime) -> bool:
    # Keep a successful observation of existence from clearing confirmation mid-transaction.
    statement = (
        update(MissingAccount)
        .where(MissingAccount.account_id == account_id, MissingAccount.first_missing_at <= cutoff)
        .values(first_missing_at=MissingAccount.first_missing_at)
    )
    return db.execute(statement).rowcount == 1


def _prepare_account(engine: Engine, account_id: int, cutoff: datetime) -> list[int] | None:
    with SpaceSession(engine) as db:
        confirmed = select(MissingAccount.account_id).where(
            MissingAccount.account_id == account_id, MissingAccount.first_missing_at <= cutoff,
        )
        if db.scalar(confirmed) is None:
            return None
        # Remove receipts before deleting the last reference that makes this account discoverable.
        db.execute(delete(WriteReceipt).where(WriteReceipt.account_id == account_id))
        # Claim confirmation after the receipt lock, so a writer waiting on a space cannot form a cycle.
        if not _claim_confirmation(db, account_id, cutoff):
            return None
        space_ids = _related_spaces(db, account_id)
        db.commit()
        return space_ids

def _clean_space(engine: Engine, account_id: int, space_id: int, cutoff: datetime) -> bool:
    with SpaceSession(engine) as db, db.begin():
        try:
            space = spaces.lock_space(db, space_id)
        except APIError as exc:
            if exc.code != "space_not_found":
                raise
            return True
        if not _claim_confirmation(db, account_id, cutoff):
            return False

        with use_space(db, space_id):
            members = spaces.read_members(db, active_only=True)
            actor = next((member for member in members if member.account_id == account_id), None)
            if space.kind == "personal":
                if space.personal_owner_id == account_id:
                    if any(member.account_id != account_id for member in members):
                        raise RuntimeError("Inconsistent personal space membership")
                    db.delete(space)
                    db.flush()
                    return True
                if actor is not None:
                    raise RuntimeError("Inconsistent personal space owner")
            elif actor is not None:
                spaces.leave(db, space, actor, members, delete_household=True, source="system")
            delete_recipient_invite(db, account_id)
            db.flush()
    return True


def _finish_account(engine: Engine, account_id: int, cutoff: datetime) -> None:
    with SpaceSession(engine) as db, db.begin():
        if _claim_confirmation(db, account_id, cutoff) and not _related_spaces(db, account_id):
            db.execute(delete(MissingAccount).where(MissingAccount.account_id == account_id))


async def clean_confirmed(engine: Engine, account_ids: list[int], now: datetime, stop: Event) -> None:
    cutoff = _naive_utc(now) - _CONFIRM_AFTER
    for account_id in account_ids:
        if stop.is_set():
            return
        try:
            space_ids = await run_in_threadpool(_prepare_account, engine, account_id, cutoff)
        except Exception as exc:
            logger.error("Account cleanup preparation failed: %s", type(exc).__name__)
            continue

        if space_ids is None:
            continue
        complete = True
        for space_id in space_ids:
            if stop.is_set():
                return
            try:
                if not await run_in_threadpool(_clean_space, engine, account_id, space_id, cutoff):
                    break
            except Exception as exc:
                complete = False
                logger.error("Account cleanup space failed: %s", type(exc).__name__)
        else:
            if complete and not stop.is_set():
                try:
                    await run_in_threadpool(_finish_account, engine, account_id, cutoff)
                except Exception as exc:
                    logger.error("Account cleanup finalization failed: %s", type(exc).__name__)
