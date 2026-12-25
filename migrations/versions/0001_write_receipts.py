"""Create account-scoped write receipts."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "write_receipts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("account_id", sa.Integer, nullable=False),
        sa.Column("request_key", sa.String(36), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("status_code", sa.Integer, nullable=True),
        sa.Column("response_json", sa.JSON(none_as_null=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime().with_variant(DATETIME(fsp=6), "mysql"), nullable=False,
        ),
        sa.UniqueConstraint("account_id", "request_key", name="uq_write_receipts_account_key"),
    )
    op.create_index("ix_write_receipts_created_at", "write_receipts", ["created_at"])


def downgrade() -> None:
    op.drop_table("write_receipts")
