from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.auth import COOKIE, HASHER, digest
from app.core.config import Settings
from app.db.models import AuthAuditLog, AuthSession, Role, User, UserStatus
from app.main import create_app
from test_database import pg_engine  # isolated loopback-only PostgreSQL fixture

PASSWORD = "Test-Only-Admin-2026!"
ORIGIN = {"Origin": "http://localhost:8080"}


@pytest.fixture
def auth_client(pg_engine, tmp_path):
    with Session(pg_engine) as session:
        session.add(User(email="admin@example.com", full_name="Real Test Admin", password_hash=HASHER.hash(PASSWORD),
                         role=Role.ADMIN, status=UserStatus.ACTIVE, email_verified_at=datetime.now(timezone.utc)))
        session.commit()
    config = Settings(_env_file=None, database_url=None, database_url_direct=None, settings_file=tmp_path / "settings.json")
    app = create_app(config)
    app.state.database._engine = pg_engine
    with TestClient(app, headers=ORIGIN) as client:
        yield client


def login(client, **changes):
    return client.post("/api/auth/login", json={"email": "ADMIN@example.com", "password": PASSWORD, **changes})


def test_unauthenticated_api_and_socket_denied_without_database(tmp_path):
    from starlette.websockets import WebSocketDisconnect
    with TestClient(create_app(Settings(_env_file=None, database_url=None, database_url_direct=None,
                                        settings_file=tmp_path / "settings.json"))) as client:
        for path in ["/api/auth/me", "/api/robot/status", "/api/robot/telemetry", "/api/settings"]:
            assert client.get(path).status_code == 401
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/telemetry", headers=ORIGIN): pass
        assert client.get("/api/health").status_code == 200
        assert login(client).status_code == 403  # Origin required even without DB
        assert client.post("/api/auth/login", headers=ORIGIN, json={"email": "admin@example.com", "password": PASSWORD}).status_code == 503


def test_login_session_rotation_remember_and_logout(auth_client, pg_engine):
    response = login(auth_client)
    assert response.status_code == 200
    assert response.json()["full_name"] == "Real Test Admin" and response.json()["role"] == "ADMIN"
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Max-Age=172800" in cookie
    original = auth_client.cookies.get(COOKIE)
    assert len(original) == 43
    assert auth_client.get("/api/auth/me").status_code == 200
    assert auth_client.get("/api/robot/telemetry").json()["source"] == "demo"
    with auth_client.websocket_connect("/ws/telemetry", headers=ORIGIN) as ws:
        assert ws.receive_json()["source"] == "demo"
    response = login(auth_client, remember=True)
    assert "Max-Age=2592000" in response.headers["set-cookie"]
    with Session(pg_engine) as session:
        records = session.scalars(select(AuthSession)).all()
        assert len(records) == 2 and all(r.token_hash != original for r in records)
        assert session.scalar(select(AuthSession).where(AuthSession.token_hash == digest(original))).revoked_at
    assert auth_client.post("/api/auth/logout", json={}).status_code == 204
    assert auth_client.get("/api/auth/me").status_code == 401
    with Session(pg_engine) as session:
        assert all(r.revoked_at is not None for r in session.scalars(select(AuthSession)))
        assert "logout" in session.scalars(select(AuthAuditLog.event)).all()


def test_invalid_login_is_generic_audited_and_limited(auth_client, pg_engine):
    wrong = login(auth_client, password="incorrect")
    assert wrong.status_code == 401 and COOKIE not in auth_client.cookies
    unknown = login(auth_client, email="unknown@example.com", password="incorrect")
    assert wrong.json() == unknown.json()
    for _ in range(4): assert login(auth_client, password="incorrect").status_code == 401
    assert login(auth_client).status_code == 429
    with Session(pg_engine) as session:
        logs = session.scalars(select(AuthAuditLog)).all()
        assert len(logs) == 6
        assert all("password" not in str(log.context) for log in logs)
        assert session.scalar(select(AuthSession)) is None
    for _ in range(4):
        assert login(auth_client, email="unknown@example.com", password="incorrect").status_code == 401
    assert login(auth_client, email="unknown@example.com", password="incorrect").status_code == 429


def test_expired_revoked_disabled_and_unverified_users_are_denied(auth_client, pg_engine):
    assert login(auth_client).status_code == 200
    with Session(pg_engine) as session:
        record = session.scalar(select(AuthSession))
        record.created_at = datetime.now(timezone.utc) - timedelta(days=2)
        record.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
        session.commit()
    assert auth_client.get("/api/auth/me").status_code == 401
    with Session(pg_engine) as session:
        user = session.scalar(select(User)); user.status = UserStatus.DISABLED; session.commit()
    assert login(auth_client).status_code == 401
    with Session(pg_engine) as session:
        user = session.scalar(select(User)); user.status = UserStatus.PENDING; user.email_verified_at = None; session.commit()
    assert login(auth_client).status_code == 401


def test_origin_validation_payload_redaction_and_viewer_settings(auth_client, pg_engine):
    assert auth_client.post("/api/auth/login", headers={"Origin": "https://evil.invalid"}, json={"email": "admin@example.com", "password": PASSWORD}).status_code == 403
    response = auth_client.post("/api/auth/login", json={"email": "admin@example.com", "password": PASSWORD, "role": "ADMIN"})
    assert response.status_code == 422 and PASSWORD not in response.text
    assert login(auth_client).status_code == 200
    assert auth_client.post("/api/auth/logout", headers={"Origin": "https://evil.invalid"}, json={}).status_code == 403
    with Session(pg_engine) as session:
        user = session.scalar(select(User)); user.role = Role.VIEWER; session.commit()
    assert auth_client.get("/api/auth/me").json()["role"] == "VIEWER"
    assert auth_client.put("/api/settings", json={}).status_code == 403
    assert auth_client.get("/api/auth/me").headers["cache-control"] == "no-store"


def test_cookie_secure_flag(auth_client):
    auth_client.app.state.settings.auth_cookie_secure = True
    response = login(auth_client)
    assert "Secure" in response.headers["set-cookie"]


def test_concurrent_failures_cannot_bypass_login_rate_limit(auth_client, pg_engine):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=6) as executor:
        statuses = list(executor.map(lambda _: login(auth_client, password="incorrect").status_code, range(6)))
    assert sorted(statuses) == [401, 401, 401, 401, 401, 429]
    with Session(pg_engine) as session:
        assert len(session.scalars(select(AuthAuditLog).where(AuthAuditLog.event == "login")).all()) == 5
        assert session.scalar(select(AuthSession)) is None


def set_expiry(pg_engine, remaining):
    with Session(pg_engine) as session:
        record = session.scalar(select(AuthSession))
        record.created_at = datetime.now(timezone.utc) - timedelta(days=5)
        record.expires_at = datetime.now(timezone.utc) + remaining
        session.commit()


def remaining(pg_engine):
    with Session(pg_engine) as session:
        return session.scalar(select(AuthSession)).expires_at - datetime.now(timezone.utc)


def test_use_slides_idle_expiry_and_cookie_but_idle_or_revoked_sessions_end(auth_client, pg_engine):
    assert login(auth_client).status_code == 200
    assert timedelta(hours=47) < remaining(pg_engine) <= timedelta(hours=48)
    # Fresh sessions are not rewritten on every 60 s poll.
    assert "set-cookie" not in auth_client.get("/api/auth/me").headers
    set_expiry(pg_engine, timedelta(minutes=5))
    renewed = auth_client.get("/api/auth/me")
    assert renewed.status_code == 200 and "Max-Age=172800" in renewed.headers["set-cookie"]
    assert remaining(pg_engine) > timedelta(hours=47)
    # Two idle days: sign-in is required and polling cannot revive the session.
    set_expiry(pg_engine, timedelta(seconds=-1))
    assert auth_client.get("/api/auth/me").status_code == 401
    assert remaining(pg_engine) < timedelta(0)


def test_renewal_never_shortens_remembered_session_or_survives_logout(auth_client, pg_engine):
    assert login(auth_client, remember=True).status_code == 200
    assert auth_client.get("/api/auth/me").status_code == 200
    assert remaining(pg_engine) > timedelta(days=29)
    set_expiry(pg_engine, timedelta(minutes=5))
    token = auth_client.cookies.get(COOKIE)
    assert auth_client.post("/api/auth/logout", json={}).status_code == 204
    auth_client.cookies.set(COOKIE, token)
    assert auth_client.get("/api/auth/me").status_code == 401
