"""Password recovery uses isolated local PostgreSQL and mocked SMTP only."""
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.api.auth import COOKIE, HASHER, digest
from app.api.password_reset import public_origin
from app.db.models import AuthAuditLog, AuthChallenge, AuthSession, AuditOutcome, ChallengePurpose, User, UserStatus
from app.services.verification_mail import MailUnavailable
from test_auth import auth_client, pg_engine, login, PASSWORD
from test_registration import registration

NEW_PASSWORD = "Changed-Test-Password-2026!"


@pytest.fixture
def recovery(registration, monkeypatch):
    client, _ = registration
    client.app.state.settings.public_web_url = "http://localhost:8080"
    outbox = []
    monkeypatch.setattr("app.api.password_reset.send_password_reset_email", lambda settings, email, link: outbox.append((email, link)))
    return client, outbox


def forgot(client, email="admin@example.com"):
    return client.post("/api/auth/forgot-password", json={"email": email})


def reset_body(outbox):
    values = parse_qs(urlsplit(outbox[-1][1]).fragment)
    return {"challenge_id": values["challenge_id"][0], "token": values["token"][0], "password": NEW_PASSWORD}


def expire_request(engine):
    with Session(engine) as session:
        for audit in session.scalars(select(AuthAuditLog).where(AuthAuditLog.event == "forgot_password")):
            audit.created_at = datetime.now(timezone.utc) - timedelta(seconds=61)
        session.commit()


def test_real_reset_rejects_old_password_revokes_all_sessions_and_is_single_use(recovery, pg_engine):
    client, outbox = recovery
    assert login(client).status_code == 200
    assert login(client, remember=True).status_code == 200
    old_cookie = client.cookies.get(COOKIE)
    for _ in range(5): assert login(client, password="incorrect").status_code == 401
    assert login(client).status_code == 429
    response = forgot(client, " ADMIN@example.com ")
    assert response.status_code == 200 and len(outbox) == 1
    body = reset_body(outbox)
    assert body["token"] not in response.text
    url = urlsplit(outbox[0][1])
    assert url.path == "/reset-password" and not url.query and len(body["token"]) == 43
    with Session(pg_engine) as session:
        challenge = session.scalar(select(AuthChallenge))
        assert challenge.secret_hash == digest(body["token"]) and challenge.purpose == ChallengePurpose.RESET_PASSWORD
        assert challenge.expires_at - challenge.created_at == timedelta(minutes=15)
    response = client.post("/api/auth/reset-password", json=body)
    assert response.json() == {"reset": True} and "Max-Age=0" in response.headers["set-cookie"]
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers={"Cookie": f"{COOKIE}={old_cookie}"}).status_code == 401
    with Session(pg_engine) as session:
        user = session.scalar(select(User))
        assert HASHER.verify(user.password_hash, NEW_PASSWORD) and user.password_changed_at
        assert all(r.revoked_at for r in session.scalars(select(AuthSession)))
        assert session.scalar(select(AuthChallenge)).consumed_at
    assert client.post("/api/auth/reset-password", json=body).status_code == 400
    assert login(client).status_code == 401
    assert login(client, password=NEW_PASSWORD).status_code == 200  # pre-reset failures do not lock new password out


def test_known_unknown_pending_disabled_have_same_public_response(recovery, pg_engine):
    client, outbox = recovery
    known = forgot(client)
    unknown = forgot(client, "unknown@example.com")
    assert known.status_code == unknown.status_code == 200 and known.json() == unknown.json()
    assert len(outbox) == 1
    with Session(pg_engine) as session:
        user = session.scalar(select(User)); user.status = UserStatus.DISABLED; session.commit()
    expire_request(pg_engine)
    disabled = forgot(client)
    assert disabled.json() == unknown.json() and len(outbox) == 1
    with Session(pg_engine) as session:
        user = session.scalar(select(User)); user.status = UserStatus.PENDING; user.email_verified_at = None; session.commit()
    expire_request(pg_engine)
    assert forgot(client).json() == unknown.json() and len(outbox) == 1
    assert forgot(client, "unknown@example.com").status_code == 200
    assert forgot(client).status_code == forgot(client, "unknown@example.com").status_code == 429


def test_new_link_invalidates_old_and_expired_link_fails(recovery, pg_engine):
    client, outbox = recovery
    assert forgot(client).status_code == 200
    old = reset_body(outbox)
    expire_request(pg_engine)
    assert forgot(client).status_code == 200
    current = reset_body(outbox)
    assert old["token"] != current["token"]
    assert client.post("/api/auth/reset-password", json=old).status_code == 400
    with Session(pg_engine) as session:
        challenge = session.scalar(select(AuthChallenge).where(AuthChallenge.consumed_at.is_(None)))
        challenge.created_at = datetime.now(timezone.utc) - timedelta(minutes=20)
        challenge.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        session.commit()
    assert client.post("/api/auth/reset-password", json=current).status_code == 400
    assert login(client).status_code == 200  # no password changed by invalid tokens


def test_token_attempt_bounds_and_purpose_separation(recovery, pg_engine):
    client, outbox = recovery
    forgot(client)
    good = reset_body(outbox)
    bad = {**good, "token": secrets.token_urlsafe(32)}
    for _ in range(5): assert client.post("/api/auth/reset-password", json=bad).status_code == 400
    assert client.post("/api/auth/reset-password", json=good).status_code == 400
    with Session(pg_engine) as session:
        challenge = session.scalar(select(AuthChallenge)); assert challenge.attempts == 5
        challenge.purpose = ChallengePurpose.VERIFY_EMAIL
        challenge.attempts = 0; session.commit()
    assert client.post("/api/auth/reset-password", json=good).status_code == 400
    assert client.post("/api/auth/verify-email", json={"challenge_id": good["challenge_id"], "code": "123456"}).status_code == 400


def test_delivery_failure_is_audited_generic_and_cooldown_still_applies(recovery, pg_engine, monkeypatch):
    client, outbox = recovery
    def reject(*args): raise MailUnavailable("test-secret-smtp-message")
    monkeypatch.setattr("app.api.password_reset.send_password_reset_email", reject)
    response = forgot(client)
    assert response.status_code == 200 and response.json() == forgot(client, "unknown@example.com").json()
    assert "test-secret-smtp-message" not in response.text and not outbox
    with Session(pg_engine) as session:
        assert session.scalar(select(AuthChallenge)).consumed_at
        delivery = session.scalar(select(AuthAuditLog).where(AuthAuditLog.event == "password_reset_delivery"))
        assert delivery.outcome == AuditOutcome.FAILURE
    assert forgot(client).status_code == 429
    assert login(client).status_code == 200


def test_input_validation_origin_no_host_injection_or_secret_echo(recovery):
    client, outbox = recovery
    assert forgot(client, "bad-email").status_code == 422
    assert client.post("/api/auth/forgot-password", headers={"Origin": "https://evil.invalid"}, json={"email": "admin@example.com"}).status_code == 403
    response = client.post("/api/auth/reset-password", json={"challenge_id": "bad", "token": "never-echo-this-token", "password": NEW_PASSWORD})
    assert response.status_code == 422 and "never-echo-this-token" not in response.text and NEW_PASSWORD not in response.text
    assert client.post("/api/auth/forgot-password", headers={"Host": "evil.invalid"}, json={"email": "admin@example.com"}).status_code == 200
    assert urlsplit(outbox[0][1]).netloc == "localhost:8080"
    body = reset_body(outbox)
    assert client.post("/api/auth/reset-password", json={**body, "password": "weak"}).status_code == 422
    assert client.post("/api/auth/reset-password", headers={"Origin": "https://evil.invalid"}, json=body).status_code == 403
    # The console normally runs on a LAN address over HTTP; refusing it disabled Forgot Password there.
    for local in ["http://10.66.246.12:8080", "http://192.168.1.20", "http://127.0.0.1:8080"]:
        client.app.state.settings.public_web_url = local
        assert public_origin(client.app.state.settings) == local
    for invalid in ["http://8.8.8.8", "http://example.com", "https://u:pass@example.com", "https://example.com?redirect=evil", "https://example.com/#x"]:
        client.app.state.settings.public_web_url = invalid
        with pytest.raises(MailUnavailable): public_origin(client.app.state.settings)


def test_request_budget_for_unknown_emails_matches_known(recovery, pg_engine):
    client, _ = recovery
    for _ in range(5):
        assert forgot(client, "unknown@example.com").status_code == 200
        expire_request(pg_engine)
    assert forgot(client, "unknown@example.com").status_code == 429
    with Session(pg_engine) as session:
        assert session.scalar(select(func.count()).select_from(AuthChallenge)) == 0
