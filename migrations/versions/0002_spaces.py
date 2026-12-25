"""Create personal and shared spaces, members, settings and activity."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    timestamp = sa.DateTime().with_variant(DATETIME(fsp=6), "mysql")
    op.create_table(
        "spaces",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("created_by_account_id", sa.Integer, nullable=False),
        sa.Column("remover_account_id", sa.Integer),
        sa.Column(
            "personal_owner_id", sa.Integer,
            sa.Computed("CASE WHEN kind = 'personal' THEN created_by_account_id ELSE NULL END"),
        ),
        sa.CheckConstraint("kind IN ('personal', 'shared')", name="ck_spaces_kind"),
        sa.UniqueConstraint("personal_owner_id", name="uq_spaces_personal_owner_id"),
        sqlite_autoincrement=True,
    )
    op.create_table(
        "members",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("account_id", sa.Integer),
        sa.Column("name", sa.String(30), nullable=False),
        sa.Column("color", sa.String(7), nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("joined_at", timestamp, nullable=False),
        sa.Column("archived_at", timestamp),
        sa.Column("space_id", sa.Integer, sa.ForeignKey("spaces.id", ondelete="CASCADE"), nullable=False),
        sa.UniqueConstraint("space_id", "account_id", name="uq_members_space_account"),
        sa.CheckConstraint(
            "(account_id IS NULL AND archived_at IS NOT NULL) OR "
            "(account_id IS NOT NULL AND archived_at IS NULL)",
            name="ck_members_archive_account",
        ),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_members_account_id", "members", ["account_id"])
    op.create_table(
        "household_settings",
        sa.Column("space_id", sa.Integer, sa.ForeignKey("spaces.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("timezone", sa.String(100)),
    )
    op.create_table(
        "activity_log",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("member_id", sa.Integer),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("entity_type", sa.String(64), nullable=False),
        sa.Column("entity_id", sa.String(64), nullable=False),
        sa.Column("changes", sa.JSON, nullable=False),
        sa.Column("operation_id", sa.String(36), nullable=False),
        sa.Column("source", sa.String(8), nullable=False),
        sa.Column("occurred_at", timestamp, nullable=False),
        sa.Column("space_id", sa.Integer, sa.ForeignKey("spaces.id", ondelete="CASCADE"), nullable=False),
    )
    op.create_index("ix_activity_log_space_occurred", "activity_log", ["space_id", "occurred_at", "id"])


def downgrade() -> None:
    op.drop_table("activity_log")
    op.drop_table("household_settings")
    op.drop_table("members")
    op.drop_table("spaces")
