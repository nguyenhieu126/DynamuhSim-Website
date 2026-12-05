"""Native transport shares website users/sessions; PostgreSQL isolated and SMTP stubbed."""
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import COOKIE, digest
from app.db.models import AuthSession, User, Role
from test_auth import auth_client, login, PASSWORD, pg_engine
from test_registration import registration, PAYLOAD
from test_admin_users import seed

NATIVE = {"X-PBL6-Client": "native"}


def native_login(client, **changes):
    return client.post("/api/auth/login", json={"email": "admin@example.com", "password": PASSWORD, "remember": True, **changes})


def authorize(client, response):
    assert response.status_code == 200, response.text
    token = response.json()["session_token"]
    client.headers["Authorization"] = "Bearer " + token
    return token


def test_native_session_survives_client_restart_and_logout_revokes_it(auth_client, pg_engine):
    with TestClient(auth_client.app, headers=NATIVE) as native:
        response = native_login(native)
        token = authorize(native, response)
        assert "set-cookie" not in response.headers and COOKIE not in native.cookies
        assert response.json()["user"]["role"] == "ADMIN"
        assert "manage_users" in response.json()["user"]["permissions"]
        assert response.headers["cache-control"] == "no-store"
        assert native.get("/api/auth/me").status_code == 200
        assert native.get("/api/admin/users").status_code == 200
        with Session(pg_engine) as session:
            record = session.scalar(select(AuthSession).where(AuthSession.token_hash == digest(token)))
            assert record and record.token_hash != token
            assert record.expires_at > datetime.now(timezone.utc) + timedelta(days=29)
        with TestClient(auth_client.app, headers={**NATIVE, "Authorization": "Bearer " + token}) as restarted:
            assert restarted.get("/api/auth/me").json()["email"] == "admin@example.com"
            assert restarted.post("/api/auth/logout", json={}).status_code == 204
        assert native.get("/api/auth/me").status_code == 401
    assert login(auth_client).json()["role"] == "ADMIN"  # Existing cookie login is unchanged.


def test_native_opt_in_cannot_bypass_cookie_csrf_or_expose_browser_session(auth_client):
    with TestClient(auth_client.app, headers={**NATIVE, "Origin": "https://evil.invalid"}) as native:
        assert native_login(native).status_code == 403
    browser = login(auth_client)
    assert "session_token" not in browser.json() and "HttpOnly" in browser.headers["set-cookie"]
    with TestClient(auth_client.app, headers=NATIVE) as mixed:
        mixed.cookies.set(COOKIE, auth_client.cookies.get(COOKIE))
        assert native_login(mixed).status_code == 403
        assert mixed.post("/api/auth/logout", json={}).status_code == 403
    with TestClient(auth_client.app, headers={**NATIVE, "Origin": "http://localhost:8080"}) as browser_like:
        response = native_login(browser_like)
        assert response.status_code == 200
        assert "session_token" not in response.json() and "HttpOnly" in response.headers["set-cookie"]
    with TestClient(auth_client.app) as absent:
        assert native_login(absent).status_code == 403
        assert absent.get("/api/auth/me", headers={"Authorization": "Bearer " + "x" * 43}).status_code == 401


def test_native_register_verify_and_website_manage_users_share_accounts(registration, pg_engine):
    web, outbox = registration
    with TestClient(web.app, headers=NATIVE) as native:
        assert native.post("/api/auth/register", json={**PAYLOAD, "role": "ADMIN"}).status_code == 422
        pending = native.post("/api/auth/register", json=PAYLOAD)
        assert pending.status_code == 201 and outbox
        challenge_id = pending.json()["challenge_id"]
        assert native.post("/api/auth/verify-email", json={"challenge_id": challenge_id, "code": outbox[-1][1]}).json() == {"verified": True}
        assert native.get("/api/auth/me").status_code == 401
        authorize(native, native_login(native, email=PAYLOAD["email"], password=PAYLOAD["password"]))
        assert native.get("/api/auth/me").json()["role"] == "VIEWER"
        assert native.get("/api/admin/users").status_code == 403
        assert login(web).status_code == 200
        record = web.get("/api/admin/users", params={"q": "new@example.com"}).json()["items"][0]
        assert record["role"] == "VIEWER" and record["status"] == "ACTIVE"


def test_web_role_change_and_expiry_invalidate_native_sessions(auth_client, pg_engine):
    target, email = seed(pg_engine)
    with TestClient(auth_client.app, headers=NATIVE) as native:
        token = authorize(native, native_login(native, email=email))
        assert login(auth_client).status_code == 200
        assert auth_client.post(f"/api/admin/users/{target}", json={"full_name": "Updated Operator", "role": "OPERATOR"}).status_code == 200
        assert native.get("/api/auth/me").status_code == 401
        token = authorize(native, native_login(native, email=email))
        assert native.get("/api/auth/me").json()["role"] == "OPERATOR"
        assert native.get("/api/admin/users").status_code == 403
        with Session(pg_engine) as session, session.begin():
            record = session.scalar(select(AuthSession).where(AuthSession.token_hash == digest(token)))
            record.created_at = datetime.now(timezone.utc) - timedelta(days=2)
            record.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
        assert native.get("/api/auth/me").status_code == 401


def test_native_password_reset_uses_website_link_and_revokes_all_sessions(registration, pg_engine, monkeypatch):
    web, _ = registration
    outbox = []
    monkeypatch.setattr("app.api.password_reset.send_password_reset_email", lambda config, email, link: outbox.append(link))
    with TestClient(web.app, headers=NATIVE) as native:
        authorize(native, native_login(native))
        response = native.post("/api/auth/forgot-password", json={"email": "admin@example.com"})
        assert response.status_code == 200 and outbox
        link = urlsplit(outbox[0]); params = parse_qs(link.fragment)
        assert link.path == "/reset-password" and not link.query
        body = {"challenge_id": params["challenge_id"][0], "token": params["token"][0], "password": "New-Mobile-2026!"}
        assert native.post("/api/auth/reset-password", json=body).json() == {"reset": True}
        assert native.get("/api/auth/me").status_code == 401
        assert native.post("/api/auth/reset-password", json=body).status_code == 400
        assert native_login(native).status_code == 401
        assert native_login(native, password=body["password"]).status_code == 200


def test_website_registered_account_can_sign_in_on_mobile(registration):
    web, outbox = registration
    pending = web.post("/api/auth/register", json=PAYLOAD)
    assert pending.status_code == 201
    assert web.post("/api/auth/verify-email", json={"challenge_id": pending.json()["challenge_id"], "code": outbox[-1][1]}).json() == {"verified": True}
    with TestClient(web.app, headers=NATIVE) as native:
        authorize(native, native_login(native, email=PAYLOAD["email"], password=PAYLOAD["password"]))
        assert native.get("/api/auth/me").json()["role"] == "VIEWER"
