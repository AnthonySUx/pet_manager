"""Open Stock Manager households and manage invitations."""

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from sqlalchemy import and_, literal, select
from sqlalchemy.orm import aliased
from starlette.concurrency import run_in_threadpool

from pet_manager.api import auth
from pet_manager.api import invite_services as service
from pet_manager.api.account_client import InboundUUID, Subject
from pet_manager.api.accounts import get_or_insert_account
from pet_manager.api.db import begin_write
from pet_manager.api import space_services as spaces
from pet_manager.api.errors import APIError
from pet_manager.api.idempotency import WriteRoute, retryable, retry_transaction
from pet_manager.api.models import Account as LocalAccount, DeletedSubject, Invitation, Member, Space, utcnow
from pet_manager.api.space_scope import use_space
from pet_manager.api.spaces import Account, DB, Color, MemberName, SpaceName, SpaceResponse, _space_id
from pet_manager.api.stock_households import PositiveID, StockHouseholds, StockMember, StockSpace

router = APIRouter(route_class=WriteRoute)


def _distinct(ids):
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate identifiers")
    return ids


IDList = Annotated[list[PositiveID], Field(min_length=1, max_length=50), AfterValidator(_distinct)]
SubjectList = Annotated[list[InboundUUID], Field(min_length=1, max_length=50), AfterValidator(_distinct)]


class ImportRequest(BaseModel):
    source_space_ids: IDList
    timezone: str = Field(default=None)


class MembersRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["members"]
    account_ids: SubjectList


class CodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["code"]


InviteRequest = Annotated[MembersRequest | CodeRequest, Field(discriminator="type")]


class JoinRequest(BaseModel):
    code: str = Field(max_length=32)


class ImportCandidate(BaseModel):
    source_space_id: int
    name: SpaceName
    member_count: int
    status: Literal["available", "joined", "invited", "opened"]
    space_id: int | None = None
    invitation_id: int | None = None
    opened_by: str | None = None


class ImportResult(BaseModel):
    source_space_id: int
    status: Literal["opened", "joined", "already_opened", "not_found"]
    space: SpaceResponse | None = None
    opened_by: str | None = None


class ImportResponse(BaseModel):
    results: list[ImportResult]


class InviteCandidate(BaseModel):
    account_id: Subject
    name: MemberName
    color: Color
    invite_id: int | None


class Inviter(BaseModel):
    member_id: int
    name: str


class Invite(BaseModel):
    id: int
    type: Literal["member", "code"]
    status: Literal["pending"]
    account_id: Subject | None
    name: str | None
    color: str | None
    code: str | None
    invited_by: Inviter | None
    created_at: datetime
    expires_at: datetime | None


class InviteResponse(BaseModel):
    invites: list[Invite]


class IncomingInvitation(BaseModel):
    id: int
    space_name: str
    member_count: int
    invited_by_name: str | None
    created_at: datetime


@dataclass(frozen=True)
class PreparedImport:
    body: ImportRequest
    sources: dict[int, tuple[StockSpace, StockMember]]


async def _prepare_import(body: ImportRequest, request: Request, account: Account) -> PreparedImport:
    sources = await StockHouseholds(request, account).import_sources(body.source_space_ids)
    return PreparedImport(body, sources)


def _import_candidates(db, account, stock_spaces):
    result = []
    for stock in stock_spaces.values():
        candidate = ImportCandidate(
            source_space_id=stock.id, name=stock.name, member_count=stock.member_count, status="available",
        )
        imported = service.imported_space(db, stock.id, account.id)
        if imported is not None:
            space, members, invite_id = imported
            if any(member.account_id == account.id for member in members):
                candidate.status = "joined"
                candidate.space_id = space.id
            else:
                candidate.invitation_id = invite_id
                candidate.opened_by = service.remover_name(space, members)
                candidate.status = "invited" if invite_id is not None else "opened"
        result.append(candidate)
    return result


@router.get("/spaces/import-candidates", response_model=list[ImportCandidate])
async def import_candidates(request: Request, account: Account, db: DB):
    stock_spaces = await StockHouseholds(request, account).spaces()
    return await run_in_threadpool(_import_candidates, db, account, stock_spaces)


@router.post("/spaces/import", response_model=ImportResponse)
@retryable
def import_spaces(prepared: Annotated[PreparedImport, Depends(_prepare_import)], account: Account, db: DB):
    spaces.validate_timezone(prepared.body.timezone)
    results = {}
    for source_id, (stock, sender) in sorted(prepared.sources.items()):
        status, space, opened_by = service.import_one(db, account, stock, sender, prepared.body.timezone)
        results[source_id] = ImportResult(source_space_id=source_id, status=status, space=space, opened_by=opened_by)
    response = {
        "results": [
            results.get(source_id) or ImportResult(source_space_id=source_id, status="not_found")
            for source_id in prepared.body.source_space_ids
        ],
    }
    db.commit()
    return response


def _invite_source(db, account_id, space_id, *, posting):
    with use_space(db, space_id):
        space = db.scalar(
            select(Space).join(Member, Member.space_id == Space.id).where(
                Space.id == space_id, Member.account_id == account_id, Member.archived_at.is_(None),
            ),
        )
        if space is None:
            raise spaces.space_not_found()
        if posting:
            spaces.require_shared(space)
        source_id = space.source_space_id
    db.rollback()
    return source_id


async def _read_source(request, db, account, space_id, *, posting):
    source_id = await run_in_threadpool(_invite_source, db, account.id, space_id, posting=posting)
    if source_id is None:
        raise service.unavailable()
    stock_members = await StockHouseholds(request, account).members(source_id)
    if stock_members is None:
        raise service.unavailable()
    return stock_members


def _invite_candidates(db, account_id, space_id, stock_members):
    with use_space(db, space_id):
        membership = select(Member.account_id, literal(None)).where(
            Member.space_id == space_id, Member.archived_at.is_(None),
        )
        invitations = select(Invitation.account_id, Invitation.id).where(
            Invitation.space_id == space_id, Invitation.account_id.is_not(None),
        )
        rows = db.execute(membership.union_all(invitations)).all()
        active = {who for who, invite_id in rows if invite_id is None}
        if account_id not in active:
            raise spaces.space_not_found()
        pending = {who: invite_id for who, invite_id in rows if invite_id is not None}
        local = {
            row.subject: row for row in db.scalars(select(LocalAccount).where(LocalAccount.subject.in_(stock_members)))
        }
        deleted = set(db.scalars(select(DeletedSubject.subject).where(DeletedSubject.subject.in_(stock_members))))
        return [
            InviteCandidate(account_id=subject, name=member.name, color=member.color,
                            invite_id=pending.get(row.id) if row is not None else None)
            for subject, member in stock_members.items()
            if subject not in deleted and (
                (row := local.get(subject)) is None or (row.state == "active" and row.id not in active)
            )
        ]


@router.get("/spaces/{space_id}/invite-candidates", response_model=list[InviteCandidate])
async def invite_candidates(space_id: str, request: Request, account: Account, db: DB):
    target = _space_id(space_id)
    stock_members = await _read_source(request, db, account, target, posting=False)
    return await run_in_threadpool(_invite_candidates, db, account.id, target, stock_members)


@router.get("/spaces/{space_id}/invites", response_model=list[Invite])
def list_invites(space_id: str, account: Account, db: DB):
    with use_space(db, _space_id(space_id)):
        inviter = aliased(Member)
        statement = (
            select(Invitation, inviter, LocalAccount.subject).select_from(Member)
            .outerjoin(Invitation, and_(Invitation.space_id == Member.space_id, service.pending(utcnow())))
            .outerjoin(inviter, inviter.id == Invitation.invited_by_member_id)
            .outerjoin(LocalAccount, LocalAccount.id == Invitation.account_id)
            .where(Member.account_id == account.id, Member.archived_at.is_(None))
            .order_by(Invitation.created_at.desc(), Invitation.id.desc())
        )
        rows = db.execute(statement).all()
        if not rows:
            raise spaces.space_not_found()
        return [service.invite_view(invite, inviter, subject=subject)
                for invite, inviter, subject in rows if invite is not None]


@dataclass(frozen=True)
class PreparedInvite:
    space_id: int
    body: InviteRequest
    stock_members: dict[str, StockMember] | None
    key: bytes


async def _prepare_invite(
    space_id: str, body: InviteRequest, request: Request, account: Account, db: DB,
) -> PreparedInvite:
    target = _space_id(space_id)
    key = service.code_key(request.app.state.account_config.invite_key)
    stock_members = None
    if isinstance(body, MembersRequest):
        stock_members = await _read_source(request, db, account, target, posting=True)
    return PreparedInvite(target, body, stock_members, key)


def _lock_invitation_accounts(db, actor, targets, stock_members):
    begin_write(db)
    subjects = set(targets) & stock_members.keys()
    known = dict(db.execute(select(LocalAccount.subject, LocalAccount.id).where(
        LocalAccount.subject.in_(subjects),
    )).all())
    locked = {}
    for local_id in sorted({actor.id, *known.values()}):
        locked[local_id] = auth.lock_account(db, local_id)
    auth.lock_authenticated(db)
    active = {}
    for subject in sorted(subjects):
        row = locked[known[subject]] if subject in known else get_or_insert_account(
            db, subject, db.info["authenticated_session"][2](),
        )
        if row is not None and row.state == "active":
            active[subject] = row.id
    return active


@router.post("/spaces/{space_id}/invites", response_model=InviteResponse, status_code=201)
@retry_transaction
def create_invites(prepared: Annotated[PreparedInvite, Depends(_prepare_invite)], account: Account,
                   db: DB, response: Response):
    if isinstance(prepared.body, MembersRequest):
        recipients = _lock_invitation_accounts(db, account, prepared.body.account_ids, prepared.stock_members)
    else:
        auth.lock_authenticated(db)
    space = spaces.lock_space(db, prepared.space_id)
    with use_space(db, space.id):
        members = spaces.read_members(db)
        actor = spaces.actor_for(members, account.id)
        spaces.require_shared(space)
        if isinstance(prepared.body, CodeRequest):
            invites = [service.mint_code(db, actor, prepared.key)]
            response.headers["Cache-Control"] = "no-store"
        else:
            invites = service.issue_member_invites(db, actor, prepared.body.account_ids,
                                                    prepared.stock_members, members, recipients)
        db.commit()
        return {"invites": invites}


@router.delete("/spaces/{space_id}/invites/{invite_id}", status_code=204)
@retryable
def cancel_invitation(space_id: str, invite_id: str, account: Account, db: DB):
    space = spaces.lock_space(db, _space_id(space_id))
    with use_space(db, space.id):
        members = spaces.read_members(db, active_only=True)
        actor = spaces.actor_for(members, account.id)
        invite = db.scalar(select(Invitation).where(service.pending(utcnow()), Invitation.id == spaces.parse_id(invite_id)))
        if invite is None:
            raise service.invitation_not_found()
        db.delete(invite)
        changes = {"type": "code"} if invite.account_id is None else {"type": "member", "name": invite.name}
        spaces.record(db, actor, "space.invite_cancel", changes=changes)
        db.commit()
    return Response(status_code=204)


def _join_key(request: Request) -> bytes:
    return service.code_key(request.app.state.account_config.invite_key)


def _lock_invited_space(db, space_id, not_found):
    if space_id is not None:
        try:
            return spaces.lock_space(db, space_id)
        except APIError as exc:
            if exc.code != "space_not_found":
                raise
    raise not_found()


@router.post("/spaces/join", response_model=SpaceResponse)
@retryable
def join_space(body: JoinRequest, account: Account, db: DB, code_key: Annotated[bytes, Depends(_join_key)]):
    digest = service.normalized_code_hash(code_key, body.code)
    target = service.locate_invitation(db, code_hash=digest)
    space = _lock_invited_space(db, target, service.invite_invalid)
    with use_space(db, space.id):
        members = spaces.read_members(db)
        invite = db.scalar(select(Invitation).where(service.pending(utcnow()), Invitation.code_hash == digest))
        if invite is None:
            raise service.invite_invalid()
        response = service.join(db, account, space, members, invite, by_code=True)
        db.commit()
        return response


@router.get("/invitations", response_model=list[IncomingInvitation])
def list_invitations(account: Account, db: DB):
    return service.incoming(db, account.id)


def _answer_invitation(invitation_id: str, account: Account, db: DB, *, accept: bool):
    invite_id = spaces.parse_id(invitation_id)
    if invite_id is None:
        raise service.invitation_not_found()
    target = service.locate_invitation(db, account_id=account.id, invitation_id=invite_id)
    space = _lock_invited_space(db, target, service.invitation_not_found)
    with use_space(db, space.id):
        members = spaces.read_members(db)
        invite = db.scalar(select(Invitation).where(
            Invitation.id == invite_id, Invitation.account_id == account.id,
        ))
        if invite is None:
            raise service.invitation_not_found()
        if accept:
            response = service.join(db, account, space, members, invite, by_code=False)
        else:
            db.delete(invite)
            response = Response(status_code=204)
        db.commit()
    return response


@router.post("/invitations/{invitation_id}/accept", response_model=SpaceResponse)
@retryable
def accept_invitation(invitation_id: str, account: Account, db: DB):
    return _answer_invitation(invitation_id, account, db, accept=True)


@router.post("/invitations/{invitation_id}/decline", status_code=204)
@retryable
def decline_invitation(invitation_id: str, account: Account, db: DB):
    return _answer_invitation(invitation_id, account, db, accept=False)
