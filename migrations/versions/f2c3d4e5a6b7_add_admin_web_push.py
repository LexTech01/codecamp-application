"""add admin web push subscriptions and delivery state

Revision ID: f2c3d4e5a6b7
Revises: f1b2c3d4e5a6
Create Date: 2026-10-02 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = "f2c3d4e5a6b7"
down_revision = "f1b2c3d4e5a6"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "notifications",
        sa.Column("dedupe_key", sa.String(length=200), nullable=True),
    )
    op.create_index(
        "ix_notifications_dedupe_key",
        "notifications",
        ["dedupe_key"],
        unique=True,
    )
    op.add_column(
        "notifications",
        sa.Column(
            "push_requested",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "notifications",
        sa.Column(
            "push_status",
            sa.String(length=20),
            nullable=False,
            server_default="not_requested",
        ),
    )
    op.add_column(
        "notifications",
        sa.Column(
            "push_attempts",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "notifications",
        sa.Column("push_error", sa.String(length=500), nullable=True),
    )
    op.add_column(
        "notifications",
        sa.Column("push_updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_notifications_push_status_attempts",
        "notifications",
        ["push_status", "push_attempts"],
    )

    op.create_table(
        "push_subscriptions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column("endpoint_hash", sa.String(length=64), nullable=False),
        sa.Column("p256dh", sa.String(length=255), nullable=False),
        sa.Column("auth", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("endpoint_hash"),
    )
    op.create_index(
        "ix_push_subscriptions_user_id",
        "push_subscriptions",
        ["user_id"],
        unique=False,
    )

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(
            sa.text(
                'ALTER TABLE "public"."push_subscriptions" '
                "ENABLE ROW LEVEL SECURITY"
            )
        )


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(
            sa.text(
                'ALTER TABLE "public"."push_subscriptions" '
                "DISABLE ROW LEVEL SECURITY"
            )
        )
    op.drop_index("ix_push_subscriptions_user_id", table_name="push_subscriptions")
    op.drop_table("push_subscriptions")
    op.drop_index("ix_notifications_push_status_attempts", table_name="notifications")
    op.drop_index("ix_notifications_dedupe_key", table_name="notifications")
    op.drop_column("notifications", "push_updated_at")
    op.drop_column("notifications", "push_error")
    op.drop_column("notifications", "push_attempts")
    op.drop_column("notifications", "push_status")
    op.drop_column("notifications", "push_requested")
    op.drop_column("notifications", "dedupe_key")
