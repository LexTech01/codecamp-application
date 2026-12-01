"""track push delivery per browser subscription

Revision ID: c8e9f1a2b3d4
Revises: f2c3d4e5a6b7
Create Date: 2026-12-01 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = "c8e9f1a2b3d4"
down_revision = "f2c3d4e5a6b7"
branch_labels = None
depends_on = None


def upgrade():
    empty_json = sa.text("'[]'")
    op.add_column(
        "notifications",
        sa.Column(
            "push_completed_subscription_ids",
            sa.JSON(),
            nullable=False,
            server_default=empty_json,
        ),
    )
    op.add_column(
        "notifications",
        sa.Column(
            "push_failed_subscription_ids",
            sa.JSON(),
            nullable=False,
            server_default=empty_json,
        ),
    )


def downgrade():
    op.drop_column("notifications", "push_failed_subscription_ids")
    op.drop_column("notifications", "push_completed_subscription_ids")
