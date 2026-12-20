"""Authentication storage. Raw passwords, session tokens and OTPs never belong here."""
import enum
import uuid
from datetime import datetime

from sqlalchemy import (JSON, Boolean, CheckConstraint, DateTime, Enum, Float, ForeignKey,
                        Index, Integer, MetaData, String, Text, UniqueConstraint, Uuid, func, text)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, validates


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_name)s",
        "uq": "uq_%(table_name)s_%(column_0_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    })


class Role(str, enum.Enum):
    ADMIN = "ADMIN"
    OPERATOR = "OPERATOR"
    VIEWER = "VIEWER"


class UserStatus(str, enum.Enum):
    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    DISABLED = "DISABLED"


class ChallengePurpose(str, enum.Enum):
    VERIFY_EMAIL = "VERIFY_EMAIL"
    RESET_PASSWORD = "RESET_PASSWORD"


class AuditOutcome(str, enum.Enum):
    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"
    DENIED = "DENIED"


def enum_type(cls, name):
    return Enum(cls, name=name, native_enum=False, create_constraint=True,
                values_callable=lambda values: [v.value for v in values])


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("email = lower(trim(email)) AND length(email) > 3", name="canonical_email"),
        CheckConstraint("length(trim(full_name)) > 0", name="full_name_not_empty"),
        CheckConstraint("length(password_hash) > 0", name="password_hash_not_empty"),
        CheckConstraint("status != 'ACTIVE' OR email_verified_at IS NOT NULL", name="active_requires_verification"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    full_name: Mapped[str] = mapped_column(String(255))
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[Role] = mapped_column(enum_type(Role, "user_role"), default=Role.VIEWER, server_default="VIEWER")
    status: Mapped[UserStatus] = mapped_column(enum_type(UserStatus, "user_status"), default=UserStatus.PENDING, server_default="PENDING")
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    @validates("email")
    def normalize_email(self, _key, value):
        return value.strip().lower()


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    __table_args__ = (
        CheckConstraint("length(token_hash) = 64", name="token_hash_length"),
        CheckConstraint("expires_at > created_at", name="positive_lifetime"),
        Index("ix_auth_sessions_user_id_expires_at", "user_id", "expires_at"),
        Index("ix_auth_sessions_expires_at", "expires_at"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ip_address: Mapped[str | None] = mapped_column(String(45))
    user_agent: Mapped[str | None] = mapped_column(Text)


class AuthChallenge(Base):
    __tablename__ = "auth_challenges"
    __table_args__ = (
        CheckConstraint("length(secret_hash) = 64", name="secret_hash_length"),
        CheckConstraint("expires_at > created_at", name="positive_lifetime"),
        CheckConstraint("max_attempts > 0 AND attempts >= 0 AND attempts <= max_attempts", name="attempt_bounds"),
        CheckConstraint("destination_email = lower(trim(destination_email))", name="canonical_email"),
        Index("ix_auth_challenges_user_id_purpose", "user_id", "purpose"),
        Index("ix_auth_challenges_expires_at", "expires_at"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    destination_email: Mapped[str] = mapped_column(String(254))
    purpose: Mapped[ChallengePurpose] = mapped_column(enum_type(ChallengePurpose, "challenge_purpose"))
    # Future OTP implementation must use keyed HMAC, not an unkeyed low-entropy OTP hash.
    secret_hash: Mapped[str] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(Integer, default=5, server_default=text("5"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuthAuditLog(Base):
    __tablename__ = "auth_audit_logs"
    __table_args__ = (Index("ix_auth_audit_logs_user_id_created_at", "user_id", "created_at"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    target_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    event: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[AuditOutcome] = mapped_column(enum_type(AuditOutcome, "audit_outcome"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    ip_address: Mapped[str | None] = mapped_column(String(45))
    # Allowlisted non-sensitive context only; never credentials or raw tokens.
    context: Mapped[dict] = mapped_column(JSON().with_variant(JSONB(), "postgresql"), default=dict, server_default=text("'{}'"))


NOTIFICATION_TYPES = (
    "GOAL_REACHED", "NAVIGATION_FAILED", "ROBOT_DISCONNECTED", "COLLISION_WARNING",
    "LOW_BATTERY", "EMERGENCY_STOP", "SYSTEM_INFO", "ROOM_RECOGNIZED", "ROOM_UNVERIFIED",
)
NOTIFICATION_TYPES_SQL = ", ".join(f"'{value}'" for value in NOTIFICATION_TYPES)


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("event_id", "user_id", name="uq_notifications_event_id_user_id"),
        CheckConstraint(f"type IN ({NOTIFICATION_TYPES_SQL})", name="type_values"),
        CheckConstraint("severity IN ('SUCCESS', 'INFO', 'WARNING', 'ERROR', 'CRITICAL')", name="severity_values"),
        CheckConstraint("email_status IN ('NOT_REQUIRED', 'PENDING', 'PROCESSING', 'SENT', 'FAILED', 'UNKNOWN')", name="email_status_values"),
        CheckConstraint("retry_count >= 0", name="nonnegative_retry_count"),
        Index("ix_notifications_user_id_is_read", "user_id", "is_read"),
        Index("ix_notifications_user_id_created_at", "user_id", "created_at"),
        Index("ix_notifications_email_status_next_attempt_at", "email_status", "next_attempt_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    user: Mapped[User] = relationship()
    event_id: Mapped[str] = mapped_column(String(160))
    type: Mapped[str] = mapped_column(String(32))
    severity: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(255))
    message: Mapped[str] = mapped_column(Text)
    recipient_email: Mapped[str] = mapped_column(String(254))
    email_status: Mapped[str] = mapped_column(String(16), default="NOT_REQUIRED", server_default="NOT_REQUIRED")
    provider_message_id: Mapped[str | None] = mapped_column(String(255))
    event_metadata: Mapped[dict] = mapped_column("metadata", JSON().with_variant(JSONB(), "postgresql"), default=dict, server_default=text("'{}'"))
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    retry_count: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


ROOM_CAPTURE_TRIGGERS = ("nav_goal_succeeded", "manual")
ROOM_CAPTURE_STATUSES = ("queued", "processing", "done", "error")
ROOM_CAPTURE_RESULTS = ("recognized", "uncertain", "not_found")
ROOM_CAPTURE_MATCHES = ("match", "mismatch", "no_expected")


def _sql_values(values):
    return ", ".join(f"'{value}'" for value in values)


class RoomCapture(Base):
    """One Jetson RGB capture and its server-side room-number recognition.

    The JPEG lives on a volume (image_path, relative to PBL6_ROOM_CAPTURE_DIR); never in the DB.
    """
    __tablename__ = "room_captures"
    __table_args__ = (
        CheckConstraint("length(id) >= 32 AND length(id) <= 39", name="id_length"),
        CheckConstraint(f"\"trigger\" IN ({_sql_values(ROOM_CAPTURE_TRIGGERS)})", name="trigger_values"),
        CheckConstraint("\"trigger\" != 'manual' OR goal_id IS NULL", name="manual_without_goal"),
        CheckConstraint(f"status IN ({_sql_values(ROOM_CAPTURE_STATUSES)})", name="status_values"),
        CheckConstraint(f"result IS NULL OR result IN ({_sql_values(ROOM_CAPTURE_RESULTS)})", name="result_values"),
        CheckConstraint(f"\"match\" IS NULL OR \"match\" IN ({_sql_values(ROOM_CAPTURE_MATCHES)})", name="match_values"),
        CheckConstraint("confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="confidence_range"),
        CheckConstraint("image_width > 0 AND image_height > 0 AND image_bytes > 0", name="image_dimensions"),
        Index("ix_room_captures_received_at", "received_at"),
        Index("ix_room_captures_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(39), primary_key=True)
    goal_id: Mapped[str | None] = mapped_column(String(32), index=True)
    trigger: Mapped[str] = mapped_column(String(24))
    robot_name: Mapped[str] = mapped_column(String(64))
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    goal_succeeded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    robot_pose: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    map_name: Mapped[str | None] = mapped_column(String(255))
    expected_room: Mapped[str | None] = mapped_column(String(32))
    expected_room_distance_m: Mapped[float | None] = mapped_column(Float)
    image_path: Mapped[str] = mapped_column(String(255))
    image_width: Mapped[int] = mapped_column(Integer)
    image_height: Mapped[int] = mapped_column(Integer)
    image_bytes: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="queued", server_default="queued")
    result: Mapped[str | None] = mapped_column(String(16))
    room_id: Mapped[str | None] = mapped_column(String(32))
    confidence: Mapped[float | None] = mapped_column(Float)
    match: Mapped[str | None] = mapped_column(String(16))
    reads: Mapped[list | None] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    timings_ms: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    model_version: Mapped[str | None] = mapped_column(String(128))
    error_message: Mapped[str | None] = mapped_column(Text)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
