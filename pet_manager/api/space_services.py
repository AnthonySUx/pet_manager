"""Space writes and membership rules."""

from itertools import count
from sqlite3 import SQLITE_CONSTRAINT_UNIQUE
from unicodedata import normalize
from uuid import uuid4
from zoneinfo import available_timezones, reset_tzpath

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from pet_manager.api.errors import APIError
from pet_manager.api.models import ActivityLog, HouseholdSettings, Invitation, Member, Space, utcnow
from pet_manager.api.space_scope import current_space, use_space

MAX_ID = 2**31 - 1
MEMBER_NAME_LENGTH = 30
DEFAULT_COLOR = "#007AFF"
_BOOTSTRAP_ATTEMPTS = 4

# Bundle the same IANA names on every host.
reset_tzpath(())
_TIMEZONES = frozenset(available_timezones())


def space_not_found() -> APIError:
    return APIError(404, "space_not_found", "Space not found")


def member_not_found() -> APIError:
    return APIError(404, "member_not_found", "Member not found")


def validate_timezone(name: str | None) -> None:
    if name is not None and name not in _TIMEZONES:
        raise APIError(422, "timezone_invalid", "Unknown time zone")


def parse_id(raw: str) -> int | None:
    digits = raw.lstrip("0")
    if digits.isascii() and digits.isdecimal() and len(digits) <= 10:
        value = int(digits)
        if value <= MAX_ID:
            return value
    return None


def member_name_key(name: str) -> str:
    return normalize("NFKC", name).casefold()


def active_members():
    return select(Member).where(Member.archived_at.is_(None), Member.account_id.is_not(None))


def require_member(db: Session, account_id: int) -> Member:
    member = db.scalar(active_members().where(Member.account_id == account_id))
    if member is None:
        raise space_not_found()
    return member


def lock_space(db: Session, space_id: int) -> Space:
    if db.get_bind().dialect.name == "sqlite":
        # SQLite has no row lock, so claim the writer before any membership reads.
        db.execute(update(Space).where(Space.id == space_id).values(id=Space.id))
    space = db.scalar(
        select(Space).where(Space.id == space_id).with_for_update().execution_options(populate_existing=True),
    )
    if space is None:
        raise space_not_found()
    return space


def read_members(db: Session, *, active_only: bool = False) -> list[Member]:
    # The space lock serializes writes even when there are no member rows to lock.
    statement = active_members() if active_only else select(Member)
    return list(db.scalars(statement.order_by(Member.id)))


def actor_for(members: list[Member], account_id: int) -> Member:
    for member in members:
        if member.account_id == account_id:
            return member
    raise space_not_found()


def _available_name(preferred: str, members: list[Member]) -> str:
    name = preferred.strip()[:MEMBER_NAME_LENGTH].rstrip()
    used = {member_name_key(member.name) for member in members if member.archived_at is None}
    if member_name_key(name) not in used:
        return name
    for number in count(2):
        suffix = f"（{number}）"
        candidate = name[:MEMBER_NAME_LENGTH - len(suffix)].rstrip() + suffix
        if member_name_key(candidate) not in used:
            return candidate


def add_member(
    db: Session, account_id: int, preferred_name: str, color: str = DEFAULT_COLOR, *, members: list[Member] | None = None,
) -> Member:
    """Add to a space whose caller already owns the write lock."""
    if members is None:
        members = read_members(db)
    member = Member(
        account_id=account_id, name=_available_name(preferred_name, members), color=color,
        position=max((row.position for row in members), default=-1) + 1,
    )
    db.add(member)
    db.flush()
    return member


def record(
    db: Session, actor: Member, action: str, *, changes: dict | None = None, source: str = "app",
) -> None:
    entity_type = action.split(".", 1)[0]
    db.add(ActivityLog(
        member_id=actor.id, action=action, entity_type=entity_type,
        entity_id=str(actor.id if entity_type == "member" else current_space(db)),
        changes=changes or {}, operation_id=str(uuid4()), source=source,
    ))


def create_space(
    db: Session, *, account_id: int, account_name: str, kind: str, name: str, timezone: str | None,
    source_space_id: int | None = None, color: str = DEFAULT_COLOR,
) -> tuple[Space, int]:
    space = Space(
        kind=kind, name=name, created_by_account_id=account_id,
        remover_account_id=account_id if kind == "shared" else None, source_space_id=source_space_id,
    )
    db.add(space)
    db.flush()
    with use_space(db, space.id):
        member = add_member(db, account_id, account_name, color, members=[])
        db.add(HouseholdSettings(timezone=timezone))
        if kind == "shared":
            record(db, member, "space.create" if source_space_id is None else "space.import")
        db.flush()
        return space, member.id


def _bootstrap_retry(db: Session, error: IntegrityError | OperationalError) -> bool:
    original = error.orig
    if db.get_bind().dialect.name == "mysql":
        code = original.args[:1]
        return code == (1213,) or (
            code == (1062,) and "uq_spaces_personal_owner_id" in str(original)
        )
    return (
        getattr(original, "sqlite_errorcode", None) == SQLITE_CONSTRAINT_UNIQUE
        and "spaces.personal_owner_id" in str(original)
    )


def ensure_personal_space(db: Session, account_id: int, account_name: str) -> None:
    for attempt in range(_BOOTSTRAP_ATTEMPTS):
        try:
            owner = select(Space.id).where(Space.personal_owner_id == account_id)
            if db.scalar(owner) is None:
                create_space(
                    db, account_id=account_id, account_name=account_name, kind="personal",
                    name=account_name.strip()[:100].rstrip(), timezone=None,
                )
            # The receipt claim and subsequent reads must start in a new transaction.
            db.commit()
            return
        except (IntegrityError, OperationalError) as error:
            retry = _bootstrap_retry(db, error)
            db.rollback()
            if not retry or attempt + 1 == _BOOTSTRAP_ATTEMPTS:
                raise


def require_shared(space: Space) -> None:
    if space.kind != "shared":
        raise APIError(409, "personal_space_locked", "This action requires a shared space")


def archive(db: Session, member: Member) -> None:
    member.archived_at = utcnow()
    member.account_id = None
    db.flush()
    db.execute(delete(Invitation).where(
        Invitation.invited_by_member_id == member.id, Invitation.code_hash.is_not(None),
    ))


def leave(
    db: Session, space: Space, actor: Member, members: list[Member], delete_household: bool, *, source: str = "app",
) -> None:
    require_shared(space)
    remaining = [member for member in members if member is not actor]
    if not remaining:
        if not delete_household:
            raise APIError(409, "last_member_confirmation_required", "Leaving deletes this household")
        record(db, actor, "space.leave", source=source)
        db.flush()
        db.delete(space)
        return
    if space.remover_account_id == actor.account_id:
        successor = min(remaining, key=lambda member: (member.joined_at, member.id))
        space.remover_account_id = successor.account_id
    archive(db, actor)
    record(db, actor, "space.leave", source=source)


def removal_target(space: Space, actor: Member, members: list[Member], member_id: int | None) -> Member:
    require_shared(space)
    if space.remover_account_id != actor.account_id or member_id == actor.id:
        raise APIError(403, "removal_not_allowed", "This member cannot remove the requested member")
    for member in members:
        if member.id == member_id:
            return member
    raise member_not_found()


def update_member(db: Session, target: Member, members: list[Member], changes: dict) -> None:
    if "name" in changes and any(
        member is not target and member_name_key(member.name) == member_name_key(changes["name"])
        for member in members
    ):
        raise APIError(422, "member_name_taken", "Member name is already in use")
    recorded = {}
    for field, value in changes.items():
        previous = getattr(target, field)
        if previous != value:
            setattr(target, field, value)
            recorded[field] = [previous, value]
    record(db, target, "member.update", changes=recorded)
