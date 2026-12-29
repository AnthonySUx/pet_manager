"""Create local identities and manage devices without an upstream session check."""

import secrets
from hmac import compare_digest
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Request, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator
from sqlalchemy import delete, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from pet_manager.api import auth
from pet_manager.api.account_client import Credential, InboundUUID, Locale, Name, login_code_invalid
from pet_manager.api.db import begin_write, get_session
from pet_manager.api.errors import APIError
from pet_manager.api.models import Account, AccountSession, DeletedSubject
from pet_manager.api.space_services import create_space

router = APIRouter()
DB = Annotated[Session, Depends(get_session)]
Actor = Annotated[auth.AccountIdentity, Depends(auth.require_account)]
DeviceName = Annotated[str, StringConstraints(min_length=1, max_length=100)]


class RequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginBody(RequestBody):
    code: Credential
    verifier: Credential
    device_name: DeviceName


class ProfilePatch(RequestBody):
    display_name: Name = None
    ui_locale: Locale = None

    @model_validator(mode="after")
    def require_change(self):
        if not self.model_fields_set:
            raise ValueError("At least one field is required")
        return self


class AccountChanged(RequestBody):
    account_id: InboundUUID


def profile(account):
    return {
        "id": account.id, "account_id": account.subject,
        "display_name": account.display_name, "ui_locale": account.ui_locale,
    }


def find_account_id(db, subject):
    return db.scalar(select(Account.id).where(Account.subject == subject))


def get_or_insert_account(db, subject, now):
    account_id = find_account_id(db, subject)
    if account_id is None:
        if db.get(DeletedSubject, subject) is not None:
            return None
        values = {"subject": subject, "created_at": now}
        if db.get_bind().dialect.name == "mysql":
            insert = mysql_insert(Account).values(**values).on_duplicate_key_update(subject=subject)
        else:
            insert = sqlite_insert(Account).values(**values).on_conflict_do_nothing(index_elements=["subject"])
        db.execute(insert)
        account_id = find_account_id(db, subject)
    row = auth.lock_account(db, account_id)
    if row is None or db.get(DeletedSubject, subject) is not None:
        return None
    return row


def _login(db, identity, device_name, now):
    begin_write(db)
    account = get_or_insert_account(db, identity.account_id, now)
    if account is None or account.state != "active" or account.session_version > identity.session_version:
        raise login_code_invalid()
    first = account.ui_locale is None
    if first:
        account.display_name = identity.display_name
        account.ui_locale = identity.locale
        create_space(
            db, account_id=account.id, account_name=account.display_name, kind="personal",
            name=account.display_name, timezone=None,
        )
    account.session_version = identity.session_version
    token = secrets.token_urlsafe(32)
    db.add(AccountSession(
        account_id=account.id, token_hash=auth.token_hash(token), device_name=device_name,
        session_version=identity.session_version, created_at=now, last_used_at=now,
    ))
    payload = {"token": token, "account": profile(account)}
    db.commit()
    return payload, first


@router.get("/auth/config")
def public_config(request: Request):
    config = request.app.state.account_config
    return {"account_service_url": str(config.url), "service_id": str(config.service_id)}


@router.post("/auth/session", status_code=201)
async def create_session(body: LoginBody, request: Request, db: DB):
    state = request.app.state
    identity = await state.account_service.redeem_login(body.code, body.verifier)
    result, first = await run_in_threadpool(_login, db, identity, body.device_name, state.clock())
    if first:
        state.account_sync.enqueue(identity.account_id)
    return result


@router.get("/account")
def get_profile(actor: Actor, db: DB):
    account = db.get(Account, actor.id)
    if account is None or account.state != "active":
        raise auth.invalid_session()
    return profile(account)


@router.patch("/account")
def update_profile(
    body: ProfilePatch, actor: Actor, db: DB,
    idempotency_key: Annotated[InboundUUID, Header(alias="Idempotency-Key")],
):
    account, _ = auth.lock_authenticated(db)
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(account, field, value)
    result = profile(account)
    db.commit()
    return result


@router.get("/auth/sessions")
def list_sessions(actor: Actor, db: DB, request: Request):
    cutoff = request.app.state.clock() - auth.SESSION_LIFETIME
    rows = db.scalars(
        select(AccountSession)
        .join(Account, Account.id == AccountSession.account_id)
        .where(
            Account.id == actor.id, Account.state == "active",
            AccountSession.session_version >= Account.session_version, AccountSession.last_used_at > cutoff,
        )
        .order_by(AccountSession.created_at.desc(), AccountSession.id.desc())
    )
    return [
        {"id": row.id, "device_name": row.device_name, "created_at": row.created_at.isoformat() + "Z",
         "last_used_at": row.last_used_at.isoformat() + "Z", "current": row.id == actor.session_id}
        for row in rows
    ]


def _delete_sessions(db, predicate):
    account, _ = auth.lock_authenticated(db)
    db.execute(delete(AccountSession).where(AccountSession.account_id == account.id, predicate))
    db.commit()
    return Response(status_code=204)


@router.delete("/auth/session", status_code=204)
def sign_out(actor: Actor, db: DB):
    return _delete_sessions(db, AccountSession.id == actor.session_id)


@router.delete("/auth/sessions/{session_id}", status_code=204)
def revoke_session(session_id: Annotated[int, Path(ge=1, le=2**31 - 1)], actor: Actor, db: DB):
    return _delete_sessions(db, AccountSession.id == session_id)


@router.post("/auth/sessions/revoke-others", status_code=204)
def revoke_other_sessions(actor: Actor, db: DB):
    return _delete_sessions(db, AccountSession.id != actor.session_id)


@router.get("/health/account-sync")
def sync_health(request: Request):
    if not request.app.state.account_sync.healthy():
        raise APIError(503, "account_sync_stale", "Account sync is stale")
    return {"status": "ok"}


class NotifyRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def dispatch(request):
            keys = request.app.state.account_config.notify_keys
            headers = request.headers.getlist("authorization")
            provided = headers[0].encode("latin-1") if len(headers) == 1 else b""
            scheme, _, token = provided.partition(b" ")
            matched = False
            for key in keys:
                matched |= compare_digest(key, token)
            if scheme.lower() != b"bearer" or not matched:
                raise APIError(401, "service_key_invalid", "Invalid service key")
            return await handle(request)

        return dispatch


internal_router = APIRouter(route_class=NotifyRoute)


@internal_router.post("/internal/account-changed", status_code=202)
async def account_changed(body: AccountChanged, request: Request, db: DB):
    def known_subject():
        try:
            return find_account_id(db, body.account_id) is not None
        finally:
            db.rollback()

    if await run_in_threadpool(known_subject):
        request.app.state.account_sync.enqueue(body.account_id)
    return Response(status_code=202)
