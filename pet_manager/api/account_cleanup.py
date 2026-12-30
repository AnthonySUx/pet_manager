"""Erase confirmed deleted accounts without removing another member's data."""

from datetime import timedelta

from sqlalchemy import delete, select, union

from pet_manager.api import auth, space_services as spaces
from pet_manager.api.db import begin_write
from pet_manager.api.models import Account, DeletedSubject, Invitation, Member, Space, WriteReceipt
from pet_manager.api.space_scope import SpaceSession, across_spaces, use_space

CONFIRM_AFTER = timedelta(hours=20)


def candidates(engine, now):
    with SpaceSession(engine) as db:
        rows = db.execute(
            select(Account.id, Account.subject)
            .where(Account.state == "deleted", Account.deleted_seen_at < now - CONFIRM_AFTER)
            .order_by(Account.id),
        ).all()
        return [(row.id, row.subject) for row in rows]


def _related_spaces(db, account_id):
    statement = union(
        select(Member.space_id).where(Member.account_id == account_id),
        select(Invitation.space_id).where(Invitation.account_id == account_id),
        select(Space.id).where(
            (Space.created_by_account_id == account_id) | (Space.remover_account_id == account_id),
        ),
    )
    with across_spaces(db):
        return sorted(db.scalars(statement))


def _still_deleted(db, account_id, now):
    begin_write(db)
    row = auth.lock_account(db, account_id)
    return row if (
        row is not None and row.state == "deleted" and row.deleted_seen_at is not None
        and row.deleted_seen_at < now - CONFIRM_AFTER
    ) else None


def _clean_space(engine, account_id, space_id, now):
    with SpaceSession(engine, autoflush=False) as db:
        if _still_deleted(db, account_id, now) is None:
            return False
        space = db.get(Space, space_id, with_for_update=True)
        if space is None:
            return True
        with use_space(db, space_id):
            members = spaces.read_members(db, active_only=True)
            actor = next((member for member in members if member.account_id == account_id), None)
            remaining = [member for member in members if member.account_id != account_id]
            if space.kind == "personal" and space.personal_owner_id == account_id:
                if remaining:
                    raise RuntimeError("Inconsistent personal space membership")
                db.delete(space)
            elif space.kind == "personal" and actor is not None:
                raise RuntimeError("Inconsistent personal space owner")
            else:
                if actor is not None:
                    spaces.leave(db, space, actor, members, delete_household=True, source="system")
                if remaining and space.kind == "shared":
                    successor = min(remaining, key=lambda member: (member.joined_at, member.id))
                    if space.remover_account_id == account_id:
                        space.remover_account_id = successor.account_id
                    if space.created_by_account_id == account_id:
                        space.created_by_account_id = successor.account_id
                db.execute(delete(Invitation).where(Invitation.account_id == account_id))
            db.commit()
    return True


def clean_account(engine, account_id, now):
    with SpaceSession(engine) as db:
        space_ids = _related_spaces(db, account_id)
    for space_id in space_ids:
        if not _clean_space(engine, account_id, space_id, now):
            return
    with SpaceSession(engine) as db:
        account = _still_deleted(db, account_id, now)
        if account is not None and not _related_spaces(db, account_id):
            db.execute(delete(WriteReceipt).where(WriteReceipt.account_id == account_id))
            auth.delete_account_sessions(db, account_id)
            # Delete the child rows before the foreign key cascade can reach them.
            db.flush()
            db.add(DeletedSubject(subject=account.subject, deleted_at=now))
            db.delete(account)
            db.commit()
