from datetime import datetime, timezone

from sqlalchemy import JSON, CheckConstraint, Computed, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy import text
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    """Use naive UTC timestamps consistently across SQLite and MySQL."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


_ACCOUNT_TIME = DateTime().with_variant(DATETIME(fsp=6), "mysql")
_ACCOUNT_TABLE = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_bin"}


class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (
        UniqueConstraint("subject", name="uq_accounts_subject"),
        CheckConstraint("state IN ('active', 'deleted')", name="ck_accounts_state"),
        CheckConstraint("session_version >= 1", name="ck_accounts_session_version"),
        Index("ix_accounts_cleanup", "state", "deleted_seen_at"),
        {**_ACCOUNT_TABLE, "sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    subject: Mapped[str] = mapped_column(String(36))
    display_name: Mapped[str | None] = mapped_column(String(30))
    ui_locale: Mapped[str | None] = mapped_column(String(5))
    session_version: Mapped[int] = mapped_column(server_default="1")
    state: Mapped[str] = mapped_column(String(7), server_default="active")
    deleted_seen_at: Mapped[datetime | None] = mapped_column(_ACCOUNT_TIME)
    created_at: Mapped[datetime] = mapped_column(_ACCOUNT_TIME, default=utcnow)


class AccountSession(Base):
    __tablename__ = "account_sessions"
    __table_args__ = (UniqueConstraint("token_hash", name="uq_account_sessions_token_hash"), _ACCOUNT_TABLE)

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64))
    device_name: Mapped[str] = mapped_column(String(100))
    session_version: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(_ACCOUNT_TIME)
    last_used_at: Mapped[datetime] = mapped_column(_ACCOUNT_TIME)


class DeletedSubject(Base):
    __tablename__ = "deleted_subjects"
    __table_args__ = (_ACCOUNT_TABLE,)

    subject: Mapped[str] = mapped_column(String(36), primary_key=True)
    deleted_at: Mapped[datetime] = mapped_column(_ACCOUNT_TIME)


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
        Index("uq_spaces_source_space_id", "source_space_id", unique=True),
        CheckConstraint("source_space_id IS NULL OR kind = 'shared'", name="ck_spaces_source_shared"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(8))
    name: Mapped[str] = mapped_column(String(100))
    created_by_account_id: Mapped[int] = mapped_column(Integer)
    remover_account_id: Mapped[int | None] = mapped_column(Integer)
    source_space_id: Mapped[int | None] = mapped_column(Integer)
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


DEFAULT_DAY_START_HOUR = 4
DEFAULT_TOPPERS_COUNT_AS_TREATS = True
DEFAULT_USE_BOWL_TARE = False


class HouseholdSettings(SpaceScoped, Base):
    __tablename__ = "household_settings"

    space_id: Mapped[int] = mapped_column(ForeignKey("spaces.id", ondelete="CASCADE"), primary_key=True)
    timezone: Mapped[str | None] = mapped_column(String(100))
    day_start_hour: Mapped[int] = mapped_column(server_default=text(str(DEFAULT_DAY_START_HOUR)))
    toppers_count_as_treats: Mapped[bool] = mapped_column(server_default=text(str(int(DEFAULT_TOPPERS_COUNT_AS_TREATS))))
    use_bowl_tare: Mapped[bool] = mapped_column(server_default=text(str(int(DEFAULT_USE_BOWL_TARE))))
    design_parameters: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))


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


class Invitation(SpaceScoped, Base):
    __tablename__ = "invitations"
    __table_args__ = (
        UniqueConstraint("space_id", "account_id", name="uq_invitations_space_account"),
        UniqueConstraint("code_hash", name="uq_invitations_code_hash"),
        Index("ix_invitations_account_id", "account_id"),
        CheckConstraint(
            "(account_id IS NOT NULL AND name IS NOT NULL AND color IS NOT NULL "
            "AND code_hash IS NULL AND expires_at IS NULL) OR "
            "(account_id IS NULL AND name IS NULL AND color IS NULL "
            "AND code_hash IS NOT NULL AND expires_at IS NOT NULL)",
            name="ck_invitations_kind",
        ),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    invited_by_member_id: Mapped[int] = mapped_column(Integer)
    account_id: Mapped[int | None] = mapped_column(Integer)
    name: Mapped[str | None] = mapped_column(String(30))
    color: Mapped[str | None] = mapped_column(String(7))
    code_hash: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime().with_variant(DATETIME(fsp=6), "mysql"), default=utcnow,
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime().with_variant(DATETIME(fsp=6), "mysql"))
