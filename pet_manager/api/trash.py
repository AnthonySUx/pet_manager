"""Restore and expire records from registered kinds."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from itertools import groupby
from uuid import uuid4

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import and_, delete, or_, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import aliased

from pet_manager.api import space_services as spaces
from pet_manager.api.errors import APIError, sanitized_stack
from pet_manager.api.idempotency import WriteRoute, retryable
from pet_manager.api.models import ActivityLog, Member, SpaceScoped, utcnow
from pet_manager.api.space_scope import SpaceSession, across_spaces, current_space, use_space
from pet_manager.api.spaces import Account, DB, SpaceHeader, _authorize_header_space, _space_id
from pet_manager.api.trash_models import Trashable

logger = logging.getLogger(__name__)
router = APIRouter(route_class=WriteRoute)

_RETENTION = timedelta(days=30)
_PURGE_BATCH_SIZE = 100


@dataclass(frozen=True)
class TrashKind:
    model: type[Trashable]
    title: Callable[[Trashable], str]


trash_kinds: dict[str, TrashKind] = {}


def register_trash_kind(kind: str, model: type[Trashable], title: Callable[[Trashable], str]) -> None:
    if not kind or len(kind) > 50 or kind in trash_kinds:
        raise ValueError("Invalid or duplicate trash kind")
    if not issubclass(model, Trashable) or not issubclass(model, SpaceScoped):
        raise TypeError("Trash kinds require a space-scoped trashable model")
    trash_kinds[kind] = TrashKind(model, title)


class TrashMember(BaseModel):
    member_id: int = Field(ge=1, le=spaces.MAX_ID)
    name: str = Field(min_length=1, max_length=spaces.MEMBER_NAME_LENGTH)


class TrashEntry(BaseModel):
    kind: str
    id: int
    title: str
    deleted_at: datetime
    deleted_by: TrashMember | None
    purge_at: datetime


def _not_found() -> APIError:
    return APIError(404, "trash_not_found", "Deleted record not found")


def _record(db: SpaceSession, actor: Member, action: str, kind: str, record_id: int, title: str) -> None:
    db.add(ActivityLog(
        member_id=actor.id, action=action, entity_type=kind, entity_id=str(record_id),
        changes={"title": title}, operation_id=str(uuid4()), source="app",
    ))


def move_to_trash(db: SpaceSession, kind: str, row: Trashable, actor: Member) -> None:
    """Soft-delete in the caller's transaction while it holds the space lock."""
    entry = trash_kinds[kind]
    if not isinstance(row, entry.model) or row.space_id != current_space(db) or actor.space_id != row.space_id:
        raise ValueError("Trash record and actor must belong to the current space")
    if row.deleted_at is not None:
        raise _not_found()
    title = entry.title(row)
    row.deleted_at = utcnow()
    row.deleted_by_member_id = actor.id
    _record(db, actor, f"{kind}.delete", kind, row.id, title)


@router.get("/trash", response_model=list[TrashEntry], operation_id="listTrash")
def list_trash(account: Account, db: DB, space_header: SpaceHeader = None):
    cutoff = utcnow() - _RETENTION
    actor = select(Member.id).where(Member.account_id == account.id, Member.archived_at.is_(None))
    entries = []
    with use_space(db, _space_id(space_header)):
        if not trash_kinds:
            if db.scalar(actor) is None:
                raise spaces.space_not_found()
            return entries
        author = aliased(Member)
        for kind, entry in trash_kinds.items():
            model = entry.model
            # The actor anchors the outer join so no rows means no current membership.
            statement = (
                select(model, author).select_from(Member)
                .outerjoin(model, and_(model.space_id == Member.space_id, model.deleted_at > cutoff))
                .outerjoin(author, and_(author.id == model.deleted_by_member_id, author.space_id == Member.space_id))
                .where(Member.account_id == account.id, Member.archived_at.is_(None))
                .execution_options(include_deleted=True)
            )
            rows = db.execute(statement).all()
            if not rows:
                raise spaces.space_not_found()
            for row, deleter in rows:
                if row is None:
                    continue
                deleted_at = row.deleted_at.replace(tzinfo=timezone.utc)
                entries.append(TrashEntry(
                    kind=kind, id=row.id, title=entry.title(row), deleted_at=deleted_at,
                    deleted_by=TrashMember(member_id=deleter.id, name=deleter.name) if deleter is not None else None,
                    purge_at=deleted_at + _RETENTION,
                ))
    return sorted(entries, key=lambda item: (item.deleted_at, item.kind, item.id), reverse=True)


@router.post(
    "/trash/{kind}/{record_id}/restore", status_code=204, response_class=Response,
    operation_id="restoreTrash", dependencies=[Depends(_authorize_header_space)],
)
@retryable
def restore_trash(kind: str, record_id: str, account: Account, db: DB, space_header: SpaceHeader = None):
    space = spaces.lock_space(db, _space_id(space_header))
    with use_space(db, space.id):
        actor = spaces.actor_for(spaces.read_members(db, active_only=True), account.id)
        entry = trash_kinds.get(kind)
        target = spaces.parse_id(record_id)
        if entry is None or target is None:
            raise _not_found()
        model = entry.model
        row = db.scalar(
            select(model)
            .where(model.id == target, model.deleted_at > utcnow() - _RETENTION)
            .execution_options(include_deleted=True),
        )
        if row is None:
            raise _not_found()
        title = entry.title(row)
        row.deleted_at = row.deleted_by_member_id = None
        _record(db, actor, "trash.restore", kind, row.id, title)
        db.commit()
    return Response(status_code=204)


def _expired_batch(engine: Engine, model: type[Trashable], cutoff: datetime, after):
    statement = (
        select(model.space_id, model.id).where(model.deleted_at <= cutoff)
        .order_by(model.space_id, model.id).limit(_PURGE_BATCH_SIZE)
        .execution_options(include_deleted=True)
    )
    if after is not None:
        statement = statement.where(or_(
            model.space_id > after.space_id,
            and_(model.space_id == after.space_id, model.id > after.id),
        ))
    with SpaceSession(engine) as db, across_spaces(db):
        return db.execute(statement).all()


def _purge_space(engine: Engine, model: type[Trashable], space_id: int, ids: list[int], cutoff: datetime) -> None:
    with SpaceSession(engine) as db, db.begin():
        try:
            spaces.lock_space(db, space_id)
        except APIError as exc:
            if exc.code != "space_not_found":
                raise
            return
        with use_space(db, space_id):
            # Discovery ran without locks so restores may have changed these rows.
            db.execute(
                delete(model).where(model.id.in_(ids), model.deleted_at <= cutoff)
                .execution_options(include_deleted=True),
            )


def purge_trash(engine: Engine) -> None:
    cutoff = utcnow() - _RETENTION
    for kind, entry in tuple(trash_kinds.items()):
        after = None
        while True:
            try:
                rows = _expired_batch(engine, entry.model, cutoff, after)
            except Exception as exc:
                logger.error("Could not find expired trash for kind %s: %s%s",
                             kind, type(exc).__name__, sanitized_stack(exc))
                break
            if not rows:
                break
            after = rows[-1]
            for space_id, batch in groupby(rows, key=lambda row: row.space_id):
                try:
                    _purge_space(engine, entry.model, space_id, [row.id for row in batch], cutoff)
                except Exception as exc:
                    logger.error("Could not purge expired trash for kind %s in space %d: %s%s",
                                 kind, space_id, type(exc).__name__, sanitized_stack(exc))
