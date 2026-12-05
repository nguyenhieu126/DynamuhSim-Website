"""Isolated PostgreSQL and mocked SMTP; never send real verification emails."""
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
from pydantic import SecretStr
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.api.auth import COOKIE
from app.core.config import Settings
from app.db.models import AuthAuditLog, AuthChallenge, AuthSession, Role, User, UserStatus
from app.services.verification_mail import MailUnavailable, require_mail_configuration, send_verification_email
from test_auth import auth_client, pg_engine, login, PASSWORD

PAYLOAD = {"full_name": "New Viewer", "email": "NEW@example.com", "password": "Test-Viewer-2026!"}


@pytest.fixture
def registration(auth_client, monkeypatch):
    settings = auth_client.app.state.settings
    settings.email_provider = "smtp"
    settings.smtp_host = "smtp-relay.brevo.com"
    settings.smtp_username = "test-only-user"
    settings.smtp_password = SecretStr("test-only-password")
    settings.email_from = "sender@example.com"
    settings.otp_pepper = SecretStr("test-only-otp-pepper-32-characters-long")
    outbox = []
    monkeypatch.setattr("app.api.registration.send_verification_email", lambda config, email, code: outbox.append((email, code)))
    return auth_client, outbox


def register(client, **changes):
    return client.post("/api/auth/register", json={**PAYLOAD, **changes})


def age_challenge(engine):
    with Session(engine) as session:
        challenge = session.scalar(select(AuthChallenge).order_by(AuthChallenge.created_at.desc()))
        challenge.created_at = datetime.now(timezone.utc) - timedelta(seconds=61)
        session.commit()


def test_register_verify_and_real_login(registration, pg_engine):
    client, outbox = registration
    response = register(client)
    assert response.status_code == 201
    pending = response.json()
    assert pending["email"] == "new@example.com" and pending["resend_after"] == 60
    assert len(outbox) == 1 and len(outbox[0][1]) == 6
    assert "code" not in pending and COOKIE not in client.cookies
    with Session(pg_engine) as session:
        user = session.scalar(select(User).where(User.email == "new@example.com"))
        challenge = session.scalar(select(AuthChallenge))
        assert user.role == Role.VIEWER and user.status == UserStatus.PENDING and user.email_verified_at is None
        assert challenge.secret_hash != outbox[0][1] and len(challenge.secret_hash) == 64
        assert user.password_hash != PAYLOAD["password"]
    assert login(client, email=PAYLOAD["email"], password=PAYLOAD["password"]).status_code == 401
    assert client.post("/api/auth/verify-email", json={"challenge_id": pending["challenge_id"], "code": outbox[0][1]}).json() == {"verified": True}
    assert client.get("/api/auth/me").status_code == 401  # Verification never creates a session.
    assert client.post("/api/auth/verify-email", json={"challenge_id": pending["challenge_id"], "code": outbox[0][1]}).status_code == 400
    assert login(client, email=PAYLOAD["email"], password=PAYLOAD["password"]).status_code == 200
    assert client.get("/api/auth/me").json()["role"] == "VIEWER"
    assert client.put("/api/settings", json={}).status_code == 403
    with Session(pg_engine) as session:
        user = session.scalar(select(User).where(User.email == "new@example.com"))
        assert user.email_verified_at and user.status == UserStatus.ACTIVE


def test_wrong_attempt_limit_expiry_and_resend_invalidate_old_code(registration, pg_engine):
    client, outbox = registration
    pending = register(client).json()
    body = {"challenge_id": pending["challenge_id"]}
    wrong = "000000" if outbox[0][1] != "000000" else "999999"
    for _ in range(5):
        assert client.post("/api/auth/verify-email", json={**body, "code": wrong}).status_code == 400
    assert client.post("/api/auth/verify-email", json={**body, "code": outbox[0][1]}).status_code == 400
    with Session(pg_engine) as session:
        assert session.scalar(select(AuthChallenge)).attempts == 5
    assert client.post("/api/auth/resend-verification", json=body).status_code == 429
    age_challenge(pg_engine)
    response = client.post("/api/auth/resend-verification", json=body)
    assert response.status_code == 200 and len(outbox) == 2
    assert client.post("/api/auth/verify-email", json={**body, "code": outbox[0][1]}).status_code == 400
    with Session(pg_engine) as session:
        challenge = session.scalar(select(AuthChallenge).where(AuthChallenge.consumed_at.is_(None)))
        challenge.created_at = datetime.now(timezone.utc) - timedelta(minutes=10)
        challenge.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        session.commit()
    assert client.post("/api/auth/verify-email", json={"challenge_id": response.json()["challenge_id"], "code": outbox[1][1]}).status_code == 400


def test_send_failure_keeps_account_pending_and_does_not_claim_sent(registration, pg_engine, monkeypatch):
    client, outbox = registration
    def reject(*args): raise MailUnavailable("test-only-secret-error")
    monkeypatch.setattr("app.api.registration.send_verification_email", reject)
    response = register(client)
    assert response.status_code == 201 and response.json()["delivery_status"] == "queued"
    assert "test-only-secret-error" not in response.text and "code" not in response.json()
    with Session(pg_engine) as session:
        user = session.scalar(select(User).where(User.email == "new@example.com"))
        assert user.status == UserStatus.PENDING and user.email_verified_at is None
        assert session.scalar(select(AuthChallenge)).consumed_at
        assert session.scalar(select(AuthSession)) is None
        assert session.scalar(select(AuthAuditLog).where(AuthAuditLog.event == "verification_delivery")).outcome.value == "FAILURE"
    assert not outbox


def test_pending_retry_keeps_password_and_role_and_rate_limits(registration, pg_engine):
    client, outbox = registration
    pending = register(client).json()
    assert register(client).status_code == 429
    age_challenge(pg_engine)
    assert register(client, password="Other-Password-2026!").status_code == 409
    assert len(outbox) == 1
    assert register(client).status_code == 201
    with Session(pg_engine) as session:
        assert session.scalar(select(func.count()).select_from(User)) == 2  # seeded Admin + pending viewer
        user = session.scalar(select(User).where(User.email == "new@example.com"))
        now = datetime.now(timezone.utc)
        session.add_all([AuthAuditLog(user_id=user.id, event="resend_verification", outcome="SUCCESS", created_at=now) for _ in range(5)])
        session.commit()
    age_challenge(pg_engine)
    assert register(client).status_code == 429


def test_registration_validation_origin_and_secret_redaction(registration):
    client, outbox = registration
    assert register(client, role="ADMIN").status_code == 422
    assert register(client, password="weak").status_code == 422
    assert register(client, email="invalid").status_code == 422
    assert client.post("/api/auth/register", headers={"Origin": "https://evil.invalid"}, json=PAYLOAD).status_code == 403
    response = client.post("/api/auth/verify-email", json={"challenge_id": "invalid", "code": "secret-must-not-leak"})
    assert response.status_code == 422 and "secret-must-not-leak" not in response.text
    assert not outbox


def mail_settings(**changes):
    return Settings(_env_file=None, smtp_host="smtp-relay.brevo.com", smtp_username="test-only",
        smtp_password=SecretStr("smtp-test-secret"), email_from="sender@example.com",
        otp_pepper=SecretStr("otp-test-secret-32-characters-long"), **changes)


def test_smtp_starttls_auth_and_acceptance():
    settings = mail_settings()
    smtp = MagicMock()
    smtp.send_message.return_value = {}
    with patch("app.services.verification_mail.smtplib.SMTP") as factory:
        factory.return_value.__enter__.return_value = smtp
        send_verification_email(settings, "recipient@example.com", "123456")
    smtp.starttls.assert_called_once()
    smtp.login.assert_called_once_with("test-only", "smtp-test-secret")
    message = smtp.send_message.call_args.args[0]
    assert "123456" in message.get_content() and message["To"] == "recipient@example.com"
    assert all("smtp-test-secret" not in value for value in [repr(settings), settings.model_dump_json()])
    smtp.send_message.return_value = {"recipient@example.com": (550, b"rejected")}
    with patch("app.services.verification_mail.smtplib.SMTP") as factory:
        factory.return_value.__enter__.return_value = smtp
        with pytest.raises(MailUnavailable): send_verification_email(settings, "recipient@example.com", "123456")
    settings.otp_pepper = SecretStr("short")
    with pytest.raises(MailUnavailable): require_mail_configuration(settings)


def test_registration_response_does_not_wait_for_smtp(registration, monkeypatch):
    import asyncio
    import json
    from threading import Event

    client, outbox = registration
    started, release, delivered = Event(), Event(), Event()
    def slow_mail(*args):
        started.set()
        if not release.wait(5):
            raise MailUnavailable("test mail timed out")
        delivered.set()
    monkeypatch.setattr("app.api.registration.send_verification_email", slow_mail)

    async def run_request():
        body = json.dumps(PAYLOAD).encode()
        consumed = False
        response_done = asyncio.Event()
        messages = []
        async def receive():
            nonlocal consumed
            if not consumed:
                consumed = True
                return {"type": "http.request", "body": body, "more_body": False}
            await asyncio.Event().wait()
        async def send(message):
            messages.append(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                response_done.set()
        scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1", "method": "POST", "scheme": "http", "path": "/api/auth/register",
            "raw_path": b"/api/auth/register", "query_string": b"", "root_path": "",
            "headers": [(b"origin", b"http://localhost:8080"), (b"content-type", b"application/json")],
            "client": ("127.0.0.1", 12345), "server": ("localhost", 8080)}
        task = asyncio.create_task(client.app(scope, receive, send))
        try:
            await asyncio.wait_for(response_done.wait(), 2)
            assert await asyncio.to_thread(started.wait, 1)
            assert not delivered.is_set()  # HTTP response is complete while SMTP is blocked.
            assert next(m["status"] for m in messages if m["type"] == "http.response.start") == 201
            result = json.loads(b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body"))
            assert result["delivery_status"] == "queued"
        finally:
            release.set()
            await task
        assert delivered.is_set()
    asyncio.run(run_request())


def test_registration_commit_failure_rolls_back_account_challenge_and_mail(registration, pg_engine):
    from sqlalchemy import event
    from sqlalchemy.exc import SQLAlchemyError
    client, outbox = registration
    def reject_commit(_connection):
        raise SQLAlchemyError("private-test-commit-error")
    event.listen(pg_engine, "commit", reject_commit)
    try:
        response = register(client)
    finally:
        event.remove(pg_engine, "commit", reject_commit)
    assert response.status_code == 503 and "private-test-commit-error" not in response.text
    assert not outbox
    with Session(pg_engine) as session:
        assert session.scalar(select(User).where(User.email == "new@example.com")) is None
        assert session.scalar(select(AuthChallenge)) is None
        assert session.scalar(select(AuthAuditLog).where(AuthAuditLog.event == "register")) is None


def test_concurrent_registration_cannot_duplicate_account_or_bypass_cooldown(registration, pg_engine):
    from concurrent.futures import ThreadPoolExecutor
    client, outbox = registration
    with ThreadPoolExecutor(max_workers=2) as workers:
        statuses = list(workers.map(lambda _: register(client).status_code, range(2)))
    assert sorted(statuses) == [201, 429]
    assert len(outbox) == 1
    with Session(pg_engine) as session:
        assert session.scalar(select(func.count()).select_from(User).where(User.email == "new@example.com")) == 1
        assert session.scalar(select(func.count()).select_from(AuthChallenge)) == 1
