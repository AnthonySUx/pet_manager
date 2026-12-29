"""Personal spaces, households and their members."""

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, model_validator
from sqlalchemy import case, func, select
from sqlalchemy.orm import aliased
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from pet_manager.api import space_services as service
from pet_manager.api import auth
from pet_manager.api.account_client import Credential, confirmation_invalid
from pet_manager.api.auth import AccountIdentity, require_account
from pet_manager.api.db import get_session
from pet_manager.api.errors import APIError
from pet_manager.api.idempotency import WriteRoute, retryable
from pet_manager.api.models import Member, Space
from pet_manager.api.space_scope import across_spaces, use_space

router = APIRouter(route_class=WriteRoute)
Account = Annotated[AccountIdentity, Depends(require_account)]
DB = Annotated[Session, Depends(get_session)]
SpaceHeader = Annotated[str | None, Header(alias="X-Space-Id")]
ConfirmationHeader = Annotated[Credential, Header(alias="X-Action-Confirmation")]
RemovalKey = Annotated[str, Header(alias="Idempotency-Key")]
SpaceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
MemberName = Annotated[str, StringConstraints(
    strip_whitespace=True, min_length=1, max_length=service.MEMBER_NAME_LENGTH,
)]
Color = Annotated[str, StringConstraints(pattern="^#[0-9A-Fa-f]{6}$")]


class NewSpace(BaseModel):
    name: SpaceName
    timezone: str = Field(default=None)


class RenameSpace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: SpaceName


class LeaveSpace(BaseModel):
    delete_household: StrictBool = False


class MemberPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: MemberName = Field(default=None)
    color: Color = Field(default=None)

    @model_validator(mode="after")
    def require_change(self):
        if not self.model_fields_set:
            raise ValueError("At least one field is required")
        return self


class SpaceResponse(BaseModel):
    id: int
    kind: Literal["personal", "shared"]
    name: str
    member_id: int
    member_count: int
    can_remove: bool
    imported: bool = False


class MemberResponse(BaseModel):
    id: int
    name: str
    color: str
    position: int
    joined_at: datetime
    archived: bool


def _space_id(raw: str | None) -> int:
    if raw is None:
        raise APIError(422, "space_required", "X-Space-Id is required")
    result = service.parse_id(raw)
    if result is None:
        raise service.space_not_found()
    return result


def _precheck_member(db: Session, account_id: int, space_id: int) -> None:
    with use_space(db, space_id):
        service.require_member(db, account_id)
    # Authorize replays here and recheck new writes under the space lock.
    db.rollback()


def _authorize_path_space(space_id: str, account: Account, db: DB) -> None:
    _precheck_member(db, account.id, _space_id(space_id))


def _authorize_header_space(account: Account, db: DB, space_header: SpaceHeader = None) -> None:
    _precheck_member(db, account.id, _space_id(space_header))


def _space_response(space: Space, account: AccountIdentity, member_id: int, count: int) -> SpaceResponse:
    return SpaceResponse(
        id=space.id, kind=space.kind, name=space.name, member_id=member_id,
        member_count=count, can_remove=space.remover_account_id == account.id, imported=space.source_space_id is not None,
    )


def _member_response(member: Member) -> MemberResponse:
    return MemberResponse(
        id=member.id, name=member.name, color=member.color, position=member.position,
        joined_at=member.joined_at.replace(tzinfo=timezone.utc), archived=member.archived_at is not None,
    )


@router.get("/spaces", response_model=list[SpaceResponse])
def list_spaces(account: Account, db: DB):
    counts = select(
        Member.space_id, func.count().label("member_count"),
    ).where(Member.archived_at.is_(None)).group_by(Member.space_id).subquery()
    statement = select(Space, Member.id, counts.c.member_count).join(
        Member, Member.space_id == Space.id,
    ).join(counts, counts.c.space_id == Space.id).where(
        Member.account_id == account.id, Member.archived_at.is_(None),
    ).order_by(case((Space.kind == "personal", 0), else_=1), Space.id)
    with across_spaces(db):
        return [_space_response(space, account, member_id, count) for space, member_id, count in db.execute(statement)]


@router.post("/spaces", response_model=SpaceResponse, status_code=201)
@retryable
def create_space(body: NewSpace, account: Account, db: DB):
    service.validate_timezone(body.timezone)
    space, member_id = service.create_space(
        db, account_id=account.id, account_name=account.display_name, kind="shared",
        name=body.name, timezone=body.timezone,
    )
    response = _space_response(space, account, member_id, 1)
    db.commit()
    return response


@router.patch("/spaces/{space_id}", response_model=SpaceResponse, dependencies=[Depends(_authorize_path_space)])
@retryable
def rename_space(space_id: str, body: RenameSpace, account: Account, db: DB):
    space = service.lock_space(db, _space_id(space_id))
    with use_space(db, space.id):
        members = service.read_members(db, active_only=True)
        actor = service.actor_for(members, account.id)
        previous = space.name
        space.name = body.name
        service.record(db, actor, "space.rename", changes={"name": [previous, body.name]})
        response = _space_response(space, account, actor.id, len(members))
        db.commit()
        return response


@router.post("/spaces/{space_id}/leave", status_code=204)
@retryable
def leave_space(space_id: str, body: LeaveSpace, account: Account, db: DB):
    space = service.lock_space(db, _space_id(space_id))
    with use_space(db, space.id):
        members = service.read_members(db, active_only=True)
        actor = service.actor_for(members, account.id)
        service.leave(db, space, actor, members, body.delete_household)
        db.commit()
    return Response(status_code=204)


@dataclass(frozen=True)
class PreparedRemoval:
    version: int | None = None
    error: APIError | None = None


def _removal_members(db, space, account_id, member_id):
    members = service.read_members(db, active_only=True)
    actor = service.actor_for(members, account_id)
    return actor, service.removal_target(space, actor, members, member_id)


def _preflight_removal(db, space_id, member_id, account_id):
    try:
        space = db.get(Space, space_id)
        if space is None:
            raise service.space_not_found()
        with use_space(db, space.id):
            _removal_members(db, space, account_id, member_id)
    finally:
        db.rollback()


def _observe_confirmation_version(db, version):
    account, _ = auth.lock_authenticated(db)
    if version > account.session_version:
        account.session_version = version
    db.commit()


async def _prepare_removal(
    space_id: str, member_id: str, account: Account, db: DB, request: Request,
    confirmation: ConfirmationHeader, idempotency_key: RemovalKey,
) -> PreparedRemoval:
    try:
        if str(UUID(idempotency_key)) != idempotency_key:
            raise ValueError
    except ValueError:
        raise APIError(422, "idempotency_key_invalid", "Idempotency-Key must be a UUID") from None
    try:
        target_space, target_member = _space_id(space_id), service.parse_id(member_id)
        await run_in_threadpool(_preflight_removal, db, target_space, target_member, account.id)
        result = await request.app.state.account_service.redeem_confirmation(
            confirmation, idempotency_key, account.subject, target_space, target_member,
        )
    except APIError as error:
        # The local receipt can still authorize an exact replay while upstream is unavailable.
        return PreparedRemoval(error=error)
    await run_in_threadpool(_observe_confirmation_version, db, result.session_version)
    return PreparedRemoval(version=result.session_version)


@router.delete("/spaces/{space_id}/members/{member_id}", status_code=204)
@retryable
def remove_member(
    space_id: str, member_id: str, account: Account, db: DB,
    prepared: Annotated[PreparedRemoval, Depends(_prepare_removal)],
):
    current, _ = auth.lock_authenticated(db)
    space = service.lock_space(db, _space_id(space_id))
    with use_space(db, space.id):
        actor, target = _removal_members(db, space, account.id, service.parse_id(member_id))
        if prepared.error is not None:
            raise prepared.error
        if prepared.version < current.session_version:
            raise confirmation_invalid()
        service.archive(db, target)
        service.record(db, actor, "space.remove", changes={"member_id": target.id})
        db.commit()
    return Response(status_code=204)


@router.get("/members", response_model=list[MemberResponse])
def list_members(account: Account, db: DB, space_header: SpaceHeader = None, include_archived: bool = False):
    with use_space(db, _space_id(space_header)):
        actor = aliased(Member)
        statement = select(Member) if include_archived else service.active_members()
        statement = (
            statement.join(actor, actor.space_id == Member.space_id)
            .where(actor.account_id == account.id, actor.archived_at.is_(None))
            .order_by(Member.position, Member.id)
        )
        members = db.scalars(statement).all()
        if not members:
            raise service.space_not_found()
        return [_member_response(member) for member in members]


@router.patch("/members/{member_id}", response_model=MemberResponse, dependencies=[Depends(_authorize_header_space)])
@retryable
def patch_member(member_id: str, body: MemberPatch, account: Account, db: DB, space_header: SpaceHeader = None):
    space = service.lock_space(db, _space_id(space_header))
    with use_space(db, space.id):
        members = service.read_members(db, active_only=True)
        actor = service.actor_for(members, account.id)
        target_id = service.parse_id(member_id)
        target = next((member for member in members if member.id == target_id), None)
        if target is None:
            raise service.member_not_found()
        if target is not actor:
            raise APIError(403, "member_not_self", "Only the member can edit their name and color")
        service.update_member(db, target, members, body.model_dump(exclude_unset=True))
        response = _member_response(target)
        db.commit()
        return response
