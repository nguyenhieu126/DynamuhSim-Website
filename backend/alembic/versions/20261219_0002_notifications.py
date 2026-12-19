"""Store per-user notifications and durable email jobs.

Revision ID: 20261219_0002
Revises: 20261127_0001
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261219_0002"
down_revision = "20261127_0001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "notifications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.String(160), nullable=False),
        sa.Column("type", sa.String(32), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("recipient_email", sa.String(254), nullable=False),
        sa.Column("email_status", sa.String(16), server_default="NOT_REQUIRED", nullable=False),
        sa.Column("provider_message_id", sa.String(255), nullable=True),
        sa.Column("metadata", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("is_read", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("retry_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE", name=op.f("fk_notifications_user_id_users")),
        sa.UniqueConstraint("event_id", "user_id", name="uq_notifications_event_id_user_id"),
        sa.CheckConstraint("type IN ('GOAL_REACHED', 'NAVIGATION_FAILED', 'ROBOT_DISCONNECTED', 'COLLISION_WARNING', 'LOW_BATTERY', 'EMERGENCY_STOP', 'SYSTEM_INFO')", name=op.f("ck_notifications_type_values")),
        sa.CheckConstraint("severity IN ('SUCCESS', 'INFO', 'WARNING', 'ERROR', 'CRITICAL')", name=op.f("ck_notifications_severity_values")),
        sa.CheckConstraint("email_status IN ('NOT_REQUIRED', 'PENDING', 'PROCESSING', 'SENT', 'FAILED', 'UNKNOWN')", name=op.f("ck_notifications_email_status_values")),
        sa.CheckConstraint("retry_count >= 0", name=op.f("ck_notifications_nonnegative_retry_count")),
    )
    op.create_index("ix_notifications_user_id_is_read", "notifications", ["user_id", "is_read"])
    op.create_index("ix_notifications_user_id_created_at", "notifications", ["user_id", "created_at"])
    op.create_index("ix_notifications_email_status_next_attempt_at", "notifications", ["email_status", "next_attempt_at"])


def downgrade():
    op.drop_table("notifications")
