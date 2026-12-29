"""Replace remote account tracking with local identities and sessions."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

_TIME = sa.DateTime().with_variant(DATETIME(fsp=6), "mysql")
_OPTIONS = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_bin"}
_REFERENCES = ("spaces", "members", "invitations", "write_receipts")


def _require_empty(tables):
    if op.get_context().as_sql:
        raise RuntimeError("Local account migration requires a live empty-database check.")
    connection = op.get_bind()
    for name in tables:
        if connection.scalar(sa.select(sa.literal(1)).select_from(sa.table(name)).limit(1)):
            raise RuntimeError("Local account migration requires an empty database. Use a new empty database.")


def upgrade():
    _require_empty(_REFERENCES)
    op.create_table(
        "accounts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("subject", sa.String(36), nullable=False),
        sa.Column("display_name", sa.String(30)),
        sa.Column("ui_locale", sa.String(5)),
        sa.Column("session_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("state", sa.String(7), nullable=False, server_default="active"),
        sa.Column("deleted_seen_at", _TIME),
        sa.Column("created_at", _TIME, nullable=False),
        sa.UniqueConstraint("subject", name="uq_accounts_subject"),
        sa.CheckConstraint("state IN ('active', 'deleted')", name="ck_accounts_state"),
        sa.CheckConstraint("session_version >= 1", name="ck_accounts_session_version"),
        sqlite_autoincrement=True, **_OPTIONS,
    )
    op.create_index("ix_accounts_cleanup", "accounts", ["state", "deleted_seen_at"])
    op.create_table(
        "account_sessions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("device_name", sa.String(100), nullable=False),
        sa.Column("session_version", sa.Integer(), nullable=False),
        sa.Column("created_at", _TIME, nullable=False),
        sa.Column("last_used_at", _TIME, nullable=False),
        sa.UniqueConstraint("token_hash", name="uq_account_sessions_token_hash"), **_OPTIONS,
    )
    op.create_index("ix_account_sessions_account_id", "account_sessions", ["account_id"])
    op.create_table(
        "deleted_subjects",
        sa.Column("subject", sa.String(36), primary_key=True),
        sa.Column("deleted_at", _TIME, nullable=False), **_OPTIONS,
    )
    op.drop_table("missing_accounts")


def downgrade():
    _require_empty((*_REFERENCES, "accounts", "deleted_subjects"))
    op.create_table(
        "missing_accounts",
        sa.Column("account_id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("first_missing_at", _TIME, nullable=False),
    )
    op.drop_table("deleted_subjects")
    op.drop_table("account_sessions")
    op.drop_table("accounts")
