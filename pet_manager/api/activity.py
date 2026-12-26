"""List activity with a cursor for the last visible entry."""

from base64 import b64decode, urlsafe_b64encode
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import aliased

from pet_manager.api.errors import APIError
from pet_manager.api.models import ActivityLog, Member
from pet_manager.api.space_scope import use_space
from pet_manager.api.space_services import MAX_ID, space_not_found
from pet_manager.api.spaces import Account, DB, MemberName, SpaceHeader, _space_id

router = APIRouter()
_CURSOR_LENGTH = 128


class ActivityMember(BaseModel):
    member_id: Annotated[int, Field(ge=1, le=MAX_ID)]
    name: MemberName


class ActivityEntry(BaseModel):
    id: int
    occurred_at: datetime
    operation_id: UUID
    member: ActivityMember | None
    source: Literal["app", "system"]
    action: str
    entity_type: str
    entity_id: str
    changes: dict[str, object]


class ActivityPage(BaseModel):
    items: list[ActivityEntry]
    next_cursor: str | None


def _encode_cursor(occurred_at: datetime, activity_id: int) -> str:
    position = f"{occurred_at.isoformat(timespec='microseconds')}|{activity_id}"
    return urlsafe_b64encode(position.encode()).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, int]:
    try:
        if not 1 <= len(cursor) <= _CURSOR_LENGTH:
            raise ValueError
        padded = cursor + "=" * (-len(cursor) % 4)
        timestamp, raw_id = b64decode(padded, altchars=b"-_", validate=True).decode("ascii").split("|")
        occurred_at = datetime.fromisoformat(timestamp)
        activity_id = int(raw_id)
        if (
            occurred_at.tzinfo is not None
            or occurred_at.year < 1000
            or not 1 <= activity_id <= MAX_ID
            or _encode_cursor(occurred_at, activity_id) != cursor
        ):
            raise ValueError
    except ValueError:
        raise APIError(422, "activity_cursor_invalid", "Invalid activity cursor") from None
    return occurred_at, activity_id


@router.get("/activity", response_model=ActivityPage, operation_id="listActivity")
def list_activity(
    account: Account,
    db: DB,
    space_header: SpaceHeader = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str, Query(json_schema_extra={"maxLength": _CURSOR_LENGTH})] = None,
    member_id: Annotated[int, Query(ge=1, le=MAX_ID)] = None,
):
    space_id = _space_id(space_header)
    entry_filters = [ActivityLog.space_id == Member.space_id]
    if member_id is not None:
        entry_filters.append(ActivityLog.member_id == member_id)
    if cursor is not None:
        occurred_at, activity_id = _decode_cursor(cursor)
        entry_filters.append(or_(
            ActivityLog.occurred_at < occurred_at,
            and_(ActivityLog.occurred_at == occurred_at, ActivityLog.id < activity_id),
        ))

    author = aliased(Member)
    # A row with no entry distinguishes an authorized empty page from a nonmember.
    statement = (
        select(ActivityLog, author).select_from(Member)
        .outerjoin(ActivityLog, and_(*entry_filters))
        .outerjoin(author, and_(author.space_id == ActivityLog.space_id, author.id == ActivityLog.member_id))
        .where(Member.account_id == account.id, Member.archived_at.is_(None))
        .order_by(ActivityLog.occurred_at.desc(), ActivityLog.id.desc())
        .limit(limit + 1)
    )
    with use_space(db, space_id):
        rows = db.execute(statement).all()
        if not rows:
            raise space_not_found()
        items = [
            ActivityEntry(
                id=entry.id, occurred_at=entry.occurred_at.replace(tzinfo=timezone.utc),
                operation_id=entry.operation_id,
                member=ActivityMember(member_id=member.id, name=member.name) if member is not None else None,
                source=entry.source, action=entry.action, entity_type=entry.entity_type,
                entity_id=entry.entity_id, changes=entry.changes,
            )
            for entry, member in rows[:limit] if entry is not None
        ]
        next_cursor = None
        if len(rows) > limit:
            last = rows[limit - 1][0]
            next_cursor = _encode_cursor(last.occurred_at, last.id)
        return ActivityPage(items=items, next_cursor=next_cursor)
