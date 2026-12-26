"""Track imported spaces and pending invitations."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    check = "source_space_id IS NULL OR kind = 'shared'"
    if op.get_context().dialect.name == "mysql":
        op.add_column("spaces", sa.Column("source_space_id", sa.Integer))
        op.create_check_constraint("ck_spaces_source_shared", "spaces", check)
    else:
        # Rebuilding the spaces table on SQLite would cascade-delete its existing children.
        op.execute(f"ALTER TABLE spaces ADD COLUMN source_space_id INTEGER CONSTRAINT ck_spaces_source_shared CHECK ({check})")
    op.create_index("uq_spaces_source_space_id", "spaces", ["source_space_id"], unique=True)
    timestamp = sa.DateTime().with_variant(DATETIME(fsp=6), "mysql")
    op.create_table(
        "invitations",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("invited_by_member_id", sa.Integer, nullable=False),
        sa.Column("account_id", sa.Integer),
        sa.Column("name", sa.String(30)),
        sa.Column("color", sa.String(7)),
        sa.Column("code_hash", sa.String(64)),
        sa.Column("created_at", timestamp, nullable=False),
        sa.Column("expires_at", timestamp),
        sa.Column("space_id", sa.Integer, sa.ForeignKey("spaces.id", ondelete="CASCADE"), nullable=False),
        sa.UniqueConstraint("space_id", "account_id", name="uq_invitations_space_account"),
        sa.UniqueConstraint("code_hash", name="uq_invitations_code_hash"),
        sa.CheckConstraint(
            "(account_id IS NOT NULL AND name IS NOT NULL AND color IS NOT NULL "
            "AND code_hash IS NULL AND expires_at IS NULL) OR "
            "(account_id IS NULL AND name IS NULL AND color IS NULL "
            "AND code_hash IS NOT NULL AND expires_at IS NOT NULL)",
            name="ck_invitations_kind",
        ),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_invitations_account_id", "invitations", ["account_id"])


def downgrade() -> None:
    op.drop_table("invitations")
    op.drop_index("uq_spaces_source_space_id", table_name="spaces")
    if op.get_context().dialect.name == "mysql":
        op.drop_constraint("ck_spaces_source_shared", "spaces", type_="check")
    op.drop_column("spaces", "source_space_id")
