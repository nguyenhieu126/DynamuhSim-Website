"""Explicit first-admin bootstrap only. This is not a public registration endpoint."""
import re
from datetime import datetime, timezone

from argon2 import PasswordHasher
from sqlalchemy import select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.db.models import AuthAuditLog, AuditOutcome, Role, User, UserStatus


class BootstrapError(ValueError):
    pass


def bootstrap_admin(engine: Engine, email: str, full_name: str, password: str):
    email = email.strip().lower()
    full_name = full_name.strip()
    if len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise BootstrapError("A valid email address is required.")
    if not full_name or len(full_name) > 255:
        raise BootstrapError("Name must contain 1–255 characters.")
    if not 12 <= len(password) <= 128:
        raise BootstrapError("Use a password of 12–128 characters.")
    if engine.dialect.name != "postgresql":
        raise BootstrapError("Bootstrap requires PostgreSQL.")
    with Session(engine) as session, session.begin():
        # Transaction-scoped lock prevents simultaneous first-admin bootstrap races.
        session.execute(text("SELECT pg_advisory_xact_lock(706206001)"))
        if session.scalar(select(User.id).where(User.role == Role.ADMIN).limit(1)) is not None:
            raise BootstrapError("An Admin already exists; bootstrap refused.")
        if session.scalar(select(User.id).where(User.email == email)) is not None:
            raise BootstrapError("Email already exists; bootstrap never promotes an existing account.")
        now = datetime.now(timezone.utc)
        user = User(email=email, full_name=full_name,
                    password_hash=PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4).hash(password),
                    role=Role.ADMIN, status=UserStatus.ACTIVE,
                    email_verified_at=now, password_changed_at=now)
        session.add(user)
        session.flush()
        session.add(AuthAuditLog(user_id=user.id, target_user_id=user.id,
                                event="bootstrap_admin", outcome=AuditOutcome.SUCCESS,
                                context={"source": "interactive_cli", "verification": "trusted_manual_bootstrap"}))
