"""Track accounts awaiting confirmation from Stock Manager."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "missing_accounts",
        sa.Column("account_id", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("first_missing_at", sa.DateTime().with_variant(DATETIME(fsp=6), "mysql"), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("missing_accounts")
