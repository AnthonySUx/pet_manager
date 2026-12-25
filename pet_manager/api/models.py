from datetime import datetime, timezone

from sqlalchemy import JSON, CheckConstraint, Computed, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    """Use naive UTC timestamps consistently across SQLite and MySQL."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class WriteReceipt(Base):
    __tablename__ = "write_receipts"
    __table_args__ = (
        UniqueConstraint("account_id", "request_key", name="uq_write_receipts_account_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    account_id: Mapped[int] = mapped_column(Integer)
    request_key: Mapped[str] = mapped_column(String(36))
    fingerprint: Mapped[str] = mapped_column(String(64))
    status_code: Mapped[int | None] = mapped_column(Integer)
    response_json: Mapped[object | None] = mapped_column(JSON(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime().with_variant(DATETIME(fsp=6), "mysql"), default=utcnow, index=True,
    )


class Space(Base):
    __tablename__ = "spaces"
    __table_args__ = (
        CheckConstraint("kind IN ('personal', 'shared')", name="ck_spaces_kind"),
        UniqueConstraint("personal_owner_id", name="uq_spaces_personal_owner_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(8))
    name: Mapped[str] = mapped_column(String(100))
    created_by_account_id: Mapped[int] = mapped_column(Integer)
    remover_account_id: Mapped[int | None] = mapped_column(Integer)
    personal_owner_id: Mapped[int | None] = mapped_column(
        Integer, Computed("CASE WHEN kind = 'personal' THEN created_by_account_id ELSE NULL END"),
    )


class SpaceScoped:
    space_id: Mapped[int] = mapped_column(ForeignKey("spaces.id", ondelete="CASCADE"))


class Member(SpaceScoped, Base):
    __tablename__ = "members"
    __table_args__ = (
        UniqueConstraint("space_id", "account_id", name="uq_members_space_account"),
        CheckConstraint(
            "(account_id IS NULL AND archived_at IS NOT NULL) OR "
            "(account_id IS NOT NULL AND archived_at IS NULL)",
            name="ck_members_archive_account",
        ),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int | None] = mapped_column(Integer, index=True)
    name: Mapped[str] = mapped_column(String(30))
    color: Mapped[str] = mapped_column(String(7))
    position: Mapped[int] = mapped_column(Integer)
    joined_at: Mapped[datetime] = mapped_column(
        DateTime().with_variant(DATETIME(fsp=6), "mysql"), default=utcnow,
    )
    archived_at: Mapped[datetime | None] = mapped_column(
        DateTime().with_variant(DATETIME(fsp=6), "mysql"),
    )


class HouseholdSettings(SpaceScoped, Base):
    __tablename__ = "household_settings"

    space_id: Mapped[int] = mapped_column(ForeignKey("spaces.id", ondelete="CASCADE"), primary_key=True)
    timezone: Mapped[str | None] = mapped_column(String(100))


class ActivityLog(SpaceScoped, Base):
    __tablename__ = "activity_log"
    __table_args__ = (Index("ix_activity_log_space_occurred", "space_id", "occurred_at", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int | None] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(64))
    entity_type: Mapped[str] = mapped_column(String(64))
    entity_id: Mapped[str] = mapped_column(String(64))
    changes: Mapped[dict] = mapped_column(JSON)
    operation_id: Mapped[str] = mapped_column(String(36))
    source: Mapped[str] = mapped_column(String(8))
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime().with_variant(DATETIME(fsp=6), "mysql"), default=utcnow,
    )
