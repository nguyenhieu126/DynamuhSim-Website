"""Store Jetson room captures and their recognition; add ROOM_* notification types.

Revision ID: 20261220_0003
Revises: 20261219_0002
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261220_0003"
down_revision = "20261219_0002"
branch_labels = None
depends_on = None

OLD_TYPES = ("GOAL_REACHED", "NAVIGATION_FAILED", "ROBOT_DISCONNECTED", "COLLISION_WARNING",
             "LOW_BATTERY", "EMERGENCY_STOP", "SYSTEM_INFO")
NEW_TYPES = OLD_TYPES + ("ROOM_RECOGNIZED", "ROOM_UNVERIFIED")


def values(items):
    return ", ".join(f"'{item}'" for item in items)


def json_type():
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade():
    op.create_table(
        "room_captures",
        sa.Column("id", sa.String(39), nullable=False),
        sa.Column("goal_id", sa.String(32), nullable=True),
        sa.Column("trigger", sa.String(24), nullable=False),
        sa.Column("robot_name", sa.String(64), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("goal_succeeded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("robot_pose", json_type(), nullable=True),
        sa.Column("map_name", sa.String(255), nullable=True),
        sa.Column("expected_room", sa.String(32), nullable=True),
        sa.Column("expected_room_distance_m", sa.Float(), nullable=True),
        sa.Column("image_path", sa.String(255), nullable=False),
        sa.Column("image_width", sa.Integer(), nullable=False),
        sa.Column("image_height", sa.Integer(), nullable=False),
        sa.Column("image_bytes", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), server_default="queued", nullable=False),
        sa.Column("result", sa.String(16), nullable=True),
        sa.Column("room_id", sa.String(32), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("match", sa.String(16), nullable=True),
        sa.Column("reads", json_type(), nullable=True),
        sa.Column("timings_ms", json_type(), nullable=True),
        sa.Column("model_version", sa.String(128), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_room_captures")),
        sa.CheckConstraint("length(id) >= 32 AND length(id) <= 39", name=op.f("ck_room_captures_id_length")),
        sa.CheckConstraint("\"trigger\" IN ('nav_goal_succeeded', 'manual')", name=op.f("ck_room_captures_trigger_values")),
        sa.CheckConstraint("\"trigger\" != 'manual' OR goal_id IS NULL", name=op.f("ck_room_captures_manual_without_goal")),
        sa.CheckConstraint("status IN ('queued', 'processing', 'done', 'error')", name=op.f("ck_room_captures_status_values")),
        sa.CheckConstraint("result IS NULL OR result IN ('recognized', 'uncertain', 'not_found')", name=op.f("ck_room_captures_result_values")),
        sa.CheckConstraint("\"match\" IS NULL OR \"match\" IN ('match', 'mismatch', 'no_expected')", name=op.f("ck_room_captures_match_values")),
        sa.CheckConstraint("confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name=op.f("ck_room_captures_confidence_range")),
        sa.CheckConstraint("image_width > 0 AND image_height > 0 AND image_bytes > 0", name=op.f("ck_room_captures_image_dimensions")),
    )
    op.create_index("ix_room_captures_goal_id", "room_captures", ["goal_id"])
    op.create_index("ix_room_captures_received_at", "room_captures", ["received_at"])
    op.create_index("ix_room_captures_status", "room_captures", ["status"])
    op.drop_constraint(op.f("ck_notifications_type_values"), "notifications", type_="check")
    op.create_check_constraint(op.f("ck_notifications_type_values"), "notifications", f"type IN ({values(NEW_TYPES)})")


def downgrade():
    # ROOM_* notifications cannot satisfy the old constraint; remove only those rows.
    op.execute(f"DELETE FROM notifications WHERE type NOT IN ({values(OLD_TYPES)})")
    op.drop_constraint(op.f("ck_notifications_type_values"), "notifications", type_="check")
    op.create_check_constraint(op.f("ck_notifications_type_values"), "notifications", f"type IN ({values(OLD_TYPES)})")
    op.drop_table("room_captures")
