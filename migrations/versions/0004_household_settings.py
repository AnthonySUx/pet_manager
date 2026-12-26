"""Add household preferences with defaults for existing spaces."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("household_settings", sa.Column("day_start_hour", sa.Integer, nullable=False, server_default=sa.text("4")))
    op.add_column("household_settings", sa.Column("toppers_count_as_treats", sa.Boolean, nullable=False, server_default=sa.true()))
    op.add_column("household_settings", sa.Column("use_bowl_tare", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("household_settings", sa.Column("design_parameters", sa.JSON))


def downgrade() -> None:
    for column in ("design_parameters", "use_bowl_tare", "toppers_count_as_treats", "day_start_hour"):
        op.drop_column("household_settings", column)
