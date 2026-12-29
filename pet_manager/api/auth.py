"""Verify device sessions against the local database."""

import re
from dataclasses import dataclass, field
from datetime import timedelta
from hashlib import sha256
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from pet_manager.api.db import begin_write, get_session
from pet_manager.api.errors import APIError
from pet_manager.api.models import Account, AccountSession

_bearer = HTTPBearer(auto_error=False, scheme_name="session")
_token_format = re.compile(r"[A-Za-z0-9_-]{43}")
SESSION_LIFETIME = timedelta(days=30)
_SESSION_REFRESH = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class AccountIdentity:
    id: int
    display_name: str
    subject: str = field(repr=False)
    session_id: int


def invalid_session() -> APIError:
    return APIError(401, "session_invalid", "Missing, invalid or expired session")


def token_hash(token: str):
    return sha256(token.encode("ascii")).hexdigest()


def session_valid(account, session, now):
    return (
        account is not None and session is not None and account.state == "active"
        and account.id == session.account_id and session.session_version >= account.session_version
        and session.last_used_at > now - SESSION_LIFETIME
    )


def lock_account(db, account_id):
    return db.get(Account, account_id, with_for_update=True, populate_existing=True)


def lock_authenticated(db):
    begin_write(db)
    account_id, session_id, clock = db.info["authenticated_session"]
    account = lock_account(db, account_id)
    session = db.get(AccountSession, session_id, with_for_update=True, populate_existing=True)
    if not session_valid(account, session, clock()):
        raise invalid_session()
    return account, session


def require_account(
    request: Request, db: Annotated[Session, Depends(get_session)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> AccountIdentity:
    if credentials is None or _token_format.fullmatch(credentials.credentials) is None:
        raise invalid_session()

    row = db.execute(
        select(Account, AccountSession).join(AccountSession, AccountSession.account_id == Account.id)
        .where(AccountSession.token_hash == token_hash(credentials.credentials)),
    ).one_or_none()
    clock = request.app.state.clock
    now = clock()
    if row is None or not session_valid(*row, now):
        db.rollback()
        raise invalid_session()
    account, session = row
    identity = AccountIdentity(account.id, account.display_name, account.subject, session.id)
    db.info["account_id"] = account.id
    db.info["authenticated_session"] = (account.id, session.id, clock)
    read_only = request.method == "GET" and request.url.path.endswith("/invite-candidates")
    refresh = not read_only and session.last_used_at <= now - _SESSION_REFRESH
    # A later dependency may call another service. It must own no database connection.
    db.rollback()
    if refresh:
        account, session = lock_authenticated(db)
        if session.last_used_at <= now - _SESSION_REFRESH:
            session.last_used_at = now
        db.commit()
    return identity
