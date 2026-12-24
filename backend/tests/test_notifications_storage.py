"""Isolated database and mocked SMTP tests for notification delivery."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import smtplib

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import Base, Notification, Role, User, UserStatus
from app.services.notifications import record_goal_reached, process_pending
from app.services.verification_mail import send_email, MailDeliveryError


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'notifications.sqlite'}")

    @event.listens_for(engine, "connect")
    def enable_fk(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)

    class LocalDatabase:
        @contextmanager
        def session(self):
            with Session(engine, expire_on_commit=False, autoflush=False) as session:
                yield session

    database = LocalDatabase()
    with database.session() as session:
        for name, role, status, verified in (
            ("admin", Role.ADMIN, UserStatus.ACTIVE, True),
            ("operator", Role.OPERATOR, UserStatus.ACTIVE, True),
            ("viewer", Role.VIEWER, UserStatus.ACTIVE, True),
            ("disabled", Role.ADMIN, UserStatus.DISABLED, True),
            ("unverified", Role.OPERATOR, UserStatus.PENDING, False),
        ):
            session.add(User(email=f"{name}@example.com", full_name=name,
                             password_hash="test-hash", role=role, status=status,
                             email_verified_at=datetime.now(timezone.utc) if verified else None))
        session.commit()
    yield database
    engine.dispose()


def completion():
    now = datetime.now(timezone.utc)
    return SimpleNamespace(goalId="a" * 32, startedAt=now - timedelta(seconds=15),
                           completedAt=now, goal=SimpleNamespace(x=1.5, y=-2, yaw=90))


def test_recipient_filter_and_repeated_completion(db):
    result = completion()
    assert record_goal_reached(db, "PBL6-01", result) == 2
    assert record_goal_reached(db, "PBL6-01", result) == 0
    with db.session() as session:
        records = session.scalars(select(Notification)).all()
        assert {r.recipient_email for r in records} == {"admin@example.com", "operator@example.com"}
        assert all(r.email_status == "PENDING" and not r.is_read for r in records)
        assert all(r.event_metadata["goal"]["x"] == 1.5 for r in records)


def test_worker_persists_acceptance_and_no_duplicate(db):
    record_goal_reached(db, "PBL6-01", completion())
    with patch("app.services.notifications.send_email") as send:
        for _ in range(3):
            process_pending(db, Settings(_env_file=None))
        assert send.call_count == 2
    with db.session() as session:
        rows = session.scalars(select(Notification)).all()
        assert all(r.email_status == "SENT" and r.sent_at for r in rows)
        assert all(not r.is_read for r in rows)


def test_uncertain_delivery_not_retried(db):
    record_goal_reached(db, "PBL6-01", completion())
    with patch("app.services.notifications.send_email", side_effect=MailDeliveryError("UNKNOWN")) as send:
        for _ in range(4):
            process_pending(db, Settings(_env_file=None))
        assert send.call_count == 2
    with db.session() as session:
        assert all(r.email_status == "UNKNOWN" for r in session.scalars(select(Notification)))


def test_worker_rechecks_disabled_account(db):
    record_goal_reached(db, "<robot>", completion())
    with db.session() as session:
        session.scalar(select(User).where(User.role == Role.ADMIN, User.status == UserStatus.ACTIVE)).status = UserStatus.DISABLED
        session.commit()
    with patch("app.services.notifications.send_email") as send:
        for _ in range(3):
            process_pending(db, Settings(_env_file=None))
        assert send.call_count == 1
        assert send.call_args.args[1] == "operator@example.com"
        assert "&lt;robot&gt;" in send.call_args.kwargs["html"]
    with db.session() as session:
        disabled = session.scalar(select(Notification).where(Notification.recipient_email == "admin@example.com"))
        assert disabled.email_status == "NOT_REQUIRED"


def test_explicit_temporary_smtp_failure_is_retryable():
    settings = Settings(_env_file=None, smtp_host="smtp.example.invalid", smtp_username="test",
                        smtp_password="test", email_from="sender@example.com")
    smtp = MagicMock()
    smtp.send_message.side_effect = smtplib.SMTPDataError(451, b"temporary test")
    with patch("app.services.verification_mail.smtplib.SMTP") as factory:
        factory.return_value.__enter__.return_value = smtp
        with pytest.raises(MailDeliveryError) as error:
            send_email(settings, "test@example.com", "Test", "Test", html="<p>test</p>")
        assert error.value.status == "PENDING"


def test_foreign_key_and_event_recipient_uniqueness(db):
    import uuid

    record_goal_reached(db, "PBL6-01", completion())
    with db.session() as session:
        original = session.scalar(select(Notification))
        duplicate = Notification(
            user_id=original.user_id, event_id=original.event_id,
            type=original.type, severity=original.severity, title=original.title,
            message=original.message, recipient_email=original.recipient_email,
        )
        session.add(duplicate)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()
        duplicate = Notification(
            user_id=uuid.uuid4(), event_id="nonexistent-owner", type="SYSTEM_INFO",
            severity="INFO", title="Test", message="Test", recipient_email="test@example.com",
        )
        session.add(duplicate)
        with pytest.raises(IntegrityError):
            session.commit()


def test_explicit_temporary_failure_retried_at_most_three_times(db):
    record_goal_reached(db, "PBL6-01", completion())
    with patch("app.services.notifications.send_email", side_effect=MailDeliveryError("PENDING")) as send:
        for _ in range(3):
            for _ in range(2):
                process_pending(db, Settings(_env_file=None))
            with db.session() as session:
                for row in session.scalars(select(Notification)):
                    row.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
                session.commit()
        process_pending(db, Settings(_env_file=None))
        assert send.call_count == 6
    with db.session() as session:
        assert all(r.email_status == "FAILED" and r.retry_count == 3 for r in session.scalars(select(Notification)))


def test_interrupted_claim_recovers_without_resubmission(db):
    record_goal_reached(db, "PBL6-01", completion())
    with db.session() as session:
        item = session.scalar(select(Notification))
        item.email_status = "PROCESSING"
        item.claimed_at = datetime.now(timezone.utc) - timedelta(minutes=11)
        old_id = item.id
        session.commit()
    with patch("app.services.notifications.send_email") as send:
        for _ in range(3):
            process_pending(db, Settings(_env_file=None))
        assert send.call_count == 1
    with db.session() as session:
        assert session.get(Notification, old_id).email_status == "UNKNOWN"


def test_two_workers_do_not_claim_same_job(db):
    from concurrent.futures import ThreadPoolExecutor

    record_goal_reached(db, "PBL6-01", completion())
    with db.session() as session:
        session.delete(session.scalar(select(Notification)))
        session.commit()
    with patch("app.services.notifications.send_email") as send:
        with ThreadPoolExecutor(max_workers=2) as workers:
            list(workers.map(lambda _: process_pending(db, Settings(_env_file=None)), range(2)))
        assert send.call_count == 1
    with db.session() as session:
        assert session.scalar(select(Notification)).email_status == "SENT"


# Reuse the dedicated PostgreSQL migration fixture for production-dialect races.
from test_database import pg_engine  # noqa: E402,F401


def test_postgresql_concurrent_event_ingestion_and_claim(pg_engine):
    from concurrent.futures import ThreadPoolExecutor

    class LocalDatabase:
        @contextmanager
        def session(self):
            with Session(pg_engine, expire_on_commit=False, autoflush=False) as session:
                yield session

    database = LocalDatabase()
    with database.session() as session:
        session.add(User(email="admin@example.com", full_name="Admin", password_hash="test-hash",
                         role=Role.ADMIN, status=UserStatus.ACTIVE,
                         email_verified_at=datetime.now(timezone.utc)))
        session.commit()

    result = completion()
    with database.session() as session:
        session.add(User(email="later@example.com", full_name="Later Operator", password_hash="test-hash",
                         role=Role.OPERATOR, status=UserStatus.ACTIVE,
                         email_verified_at=result.completedAt + timedelta(seconds=1)))
        session.commit()
    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sorted(workers.map(lambda _: record_goal_reached(database, "PBL6-01", result), range(2))) == [0, 1]
    with patch("app.services.notifications.send_email") as send:
        with ThreadPoolExecutor(max_workers=2) as workers:
            list(workers.map(lambda _: process_pending(database, Settings(_env_file=None)), range(2)))
        assert send.call_count == 1
    with database.session() as session:
        row = session.scalars(select(Notification)).one()
        assert row.email_status == "SENT"


def test_retained_event_does_not_notify_accounts_verified_after_completion(db):
    result = completion()
    with db.session() as session:
        for user in session.scalars(select(User)):
            if user.email_verified_at:
                user.email_verified_at = result.completedAt + timedelta(seconds=1)
        session.commit()
    assert record_goal_reached(db, "PBL6-01", result) == 0


def smtp_settings():
    return Settings(_env_file=None, smtp_host="smtp.batch.invalid", smtp_username="batch",
                    smtp_password="test", email_from="sender@example.com")


def test_batch_reuses_one_smtp_connection_and_isolates_a_refused_recipient(db):
    record_goal_reached(db, "PBL6-01", completion())
    smtp = MagicMock()
    smtp.send_message.side_effect = [smtplib.SMTPRecipientsRefused({"admin@example.com": (550, b"no")}), {}]
    with patch("app.services.verification_mail.smtplib.SMTP") as factory:
        factory.return_value.__enter__.return_value = smtp
        assert process_pending(db, smtp_settings(), limit=10) == 2
    with db.session() as session:
        assert sorted(r.email_status for r in session.scalars(select(Notification))) == ["FAILED", "SENT"]

    record_goal_reached(db, "PBL6-01", SimpleNamespace(**{**vars(completion()), "goalId": "b" * 32}))
    smtp.send_message.side_effect = None
    smtp.send_message.return_value = {}
    with patch("app.services.verification_mail.smtplib.SMTP") as factory:
        factory.return_value.__enter__.return_value = smtp
        assert process_pending(db, smtp_settings(), limit=10) == 2
        assert process_pending(db, smtp_settings(), limit=10) == 0
    assert factory.call_count <= 1  # Two messages, at most one connection.


def test_new_event_wakes_the_email_worker_without_waiting_for_the_poll(db, monkeypatch):
    import asyncio
    from app.services import notification_runtime as runtime_module

    delivered = asyncio.Event()

    async def scenario():
        loop = asyncio.get_running_loop()
        runtime = runtime_module.NotificationRuntime(db, None, Settings(_env_file=None))
        worker = asyncio.create_task(runtime.run_email())
        await asyncio.sleep(.05)
        with patch("app.services.notifications.send_email",
                   side_effect=lambda *a, **k: loop.call_soon_threadsafe(delivered.set)) as send:
            await asyncio.to_thread(record_goal_reached, db, "PBL6-01", completion())
            await asyncio.wait_for(delivered.wait(), 1)
            runtime.stop.set()
            await asyncio.wait_for(worker, 2)
            assert send.call_count == 2
    asyncio.run(scenario())
