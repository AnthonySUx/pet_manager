"""Invitation storage, code protection and ordered household transactions."""

import hmac
import secrets
from datetime import timedelta, timezone
from sqlite3 import SQLITE_CONSTRAINT_UNIQUE

from sqlalchemy import and_, delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from pet_manager.api import space_services as spaces
from pet_manager.api.errors import APIError
from pet_manager.api.models import Invitation, Member, Space, utcnow
from pet_manager.api.space_scope import across_spaces
from pet_manager.api.spaces import _space_response

_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
_CODE_LENGTH = 8
_CODE_TTL = timedelta(days=7)


def unavailable() -> APIError:
    return APIError(409, "source_household_unavailable", "No stock_manager household to invite from")


def invitation_not_found() -> APIError:
    return APIError(404, "invitation_not_found", "Invitation not found")


def invite_invalid() -> APIError:
    return APIError(422, "invite_invalid", "Invalid, expired or used invitation")


def code_key(key: bytes) -> bytes:
    return hmac.digest(key, b"pet-manager/invite-code/v1", "sha256")


def _code_hash(key: bytes, code: str) -> str:
    return hmac.digest(key, code.encode("ascii"), "sha256").hex()


def normalized_code_hash(key: bytes, raw: str) -> str:
    trimmed = raw.strip()
    code = trimmed.upper()
    if not trimmed.isascii() or len(code) != _CODE_LENGTH or any(char not in _ALPHABET for char in code):
        raise invite_invalid()
    return _code_hash(key, code)


def _duplicate(db, error: IntegrityError, *, mysql: str, sqlite: str) -> bool:
    original = error.orig
    if db.get_bind().dialect.name == "mysql":
        return original.args[:1] == (1062,) and mysql in str(original)
    return getattr(original, "sqlite_errorcode", None) == SQLITE_CONSTRAINT_UNIQUE and sqlite in str(original)


def import_one(db, account, stock, sender, timezone_name):
    try:
        with db.begin_nested():
            space, member_id = spaces.create_space(
                db, account_id=account.id, account_name=sender.name, color=sender.color,
                kind="shared", name=stock.name, timezone=timezone_name, source_space_id=stock.id,
            )
    except IntegrityError as exc:
        if not _duplicate(db, exc, mysql="uq_spaces_source_space_id", sqlite="spaces.source_space_id"):
            raise
        # Read Committed sees the winner without upgrading the duplicate-key shared lock.
        space, members, _ = imported_space(db, stock.id, account.id)
        for member in members:
            if member.account_id == account.id:
                return "joined", _space_response(space, account, member.id, len(members)), None
        return "already_opened", None, remover_name(space, members)
    return "opened", _space_response(space, account, member_id, 1), None


def imported_space(db, source_id, account_id):
    # Keep permissions and member counts in the same statement's snapshot.
    statement = (
        select(Space, Member, Invitation.id)
        .outerjoin(Member, and_(Member.space_id == Space.id, Member.archived_at.is_(None)))
        .outerjoin(Invitation, and_(Invitation.space_id == Space.id, Invitation.account_id == account_id))
        .where(Space.source_space_id == source_id)
    )
    with across_spaces(db):
        rows = db.execute(statement).all()
        if not rows:
            return None
        return rows[0][0], [member for _, member, _ in rows if member is not None], rows[0][2]


def remover_name(space, members) -> str | None:
    return next((member.name for member in members if member.account_id == space.remover_account_id), None)


def pending(now):
    return Invitation.expires_at.is_(None) | (Invitation.expires_at > now)


def invite_view(invitation, inviter, *, code=None, subject=None) -> dict:
    return {
        "id": invitation.id,
        "type": "member" if invitation.account_id is not None else "code",
        "status": "pending",
        "account_id": subject,
        "name": invitation.name,
        "color": invitation.color,
        "code": code,
        "invited_by": {"member_id": inviter.id, "name": inviter.name} if inviter is not None else None,
        "created_at": invitation.created_at.replace(tzinfo=timezone.utc),
        "expires_at": (
            invitation.expires_at.replace(tzinfo=timezone.utc) if invitation.expires_at is not None else None
        ),
    }


def mint_code(db, actor, key):
    now = utcnow()
    db.execute(delete(Invitation).where(Invitation.expires_at <= now))
    for _ in range(4):
        code = "".join(secrets.choice(_ALPHABET) for _ in range(_CODE_LENGTH))
        invitation = Invitation(
            invited_by_member_id=actor.id, code_hash=_code_hash(key, code), expires_at=now + _CODE_TTL,
        )
        try:
            with db.begin_nested():
                db.add(invitation)
                db.flush()
        except IntegrityError as exc:
            if not _duplicate(db, exc, mysql="uq_invitations_code_hash", sqlite="invitations.code_hash"):
                raise
        else:
            spaces.record(db, actor, "space.invite_create", changes={"type": "code"})
            return invite_view(invitation, actor, code=code)
    raise RuntimeError("Could not generate a unique invitation code")


def issue_member_invites(db, actor, subjects, stock_members, members, recipients):
    joined = {member.account_id for member in members}
    invalid = [subject for subject in subjects if subject not in recipients or recipients[subject] in joined]
    if invalid:
        raise APIError(422, "invite_target_invalid", "Some accounts cannot be invited", account_ids=invalid)

    existing = {
        invite.account_id: invite
        for invite in db.scalars(select(Invitation).where(Invitation.account_id.in_(recipients.values())))
    }
    member_by_id = {member.id: member for member in members}
    created = []
    invitations = []
    for subject in subjects:
        account_id = recipients[subject]
        if account_id in existing:
            invitation = existing[account_id]
            inviter = member_by_id.get(invitation.invited_by_member_id)
        else:
            inviter = actor
            source = stock_members[subject]
            invitation = Invitation(
                invited_by_member_id=actor.id, account_id=account_id, name=source.name, color=source.color,
            )
            db.add(invitation)
            db.flush()
            created.append(source.name)
        invitations.append(invite_view(invitation, inviter, subject=subject))
    if created:
        spaces.record(db, actor, "space.invite_create", changes={"type": "member", "names": created})
    return invitations


def locate_invitation(db, *, account_id=None, invitation_id=None, code_hash=None) -> int | None:
    if code_hash is not None:
        condition = Invitation.code_hash == code_hash
    else:
        condition = (Invitation.account_id == account_id) & (Invitation.id == invitation_id)
    with across_spaces(db):
        return db.scalar(select(Invitation.space_id).where(condition))


def delete_recipient_invite(db, account_id):
    db.execute(delete(Invitation).where(Invitation.account_id == account_id))


def join(db, account, space, members, invitation, *, by_code):
    if any(member.account_id == account.id for member in members):
        raise APIError(409, "already_member", "Account already belongs to this space")
    name = account.display_name if by_code else invitation.name
    color = spaces.DEFAULT_COLOR if by_code else invitation.color
    member = spaces.add_member(db, account.id, name, color, members=members)
    if by_code:
        db.delete(invitation)
    delete_recipient_invite(db, account.id)
    spaces.record(db, member, "space.join", changes={"type": "code" if by_code else "member", "name": member.name})
    return _space_response(space, account, member.id, sum(row.archived_at is None for row in members) + 1)


def incoming(db, account_id):
    inviter = aliased(Member)
    counts = select(Member.space_id, func.count().label("total")).where(
        Member.archived_at.is_(None),
    ).group_by(Member.space_id).subquery()
    statement = (
        select(Invitation, Space.name, counts.c.total, inviter.name)
        .join(Space, Space.id == Invitation.space_id)
        .join(counts, counts.c.space_id == Space.id)
        .outerjoin(inviter, inviter.id == Invitation.invited_by_member_id)
        .where(Invitation.account_id == account_id)
        .order_by(Invitation.created_at.desc(), Invitation.id.desc())
    )
    with across_spaces(db):
        return [
            {
                "id": invite.id, "space_name": name, "member_count": count, "invited_by_name": inviter_name,
                "created_at": invite.created_at.replace(tzinfo=timezone.utc),
            }
            for invite, name, count, inviter_name in db.execute(statement)
        ]
