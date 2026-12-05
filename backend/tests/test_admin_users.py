"""Real Admin/session authorization against isolated PostgreSQL; SMTP is always mocked."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.auth import HASHER
from app.db.models import AuthAuditLog, AuthChallenge, AuthSession, Role, User, UserStatus
from test_auth import ORIGIN, PASSWORD, auth_client, login, pg_engine
from test_registration import registration

ROOT = "/api/admin/users"


@pytest.fixture
def admin(registration, monkeypatch):
    client, _ = registration
    invitations = []
    monkeypatch.setattr("app.api.registration.send_verification_invitation",
                        lambda settings, email, code, link: invitations.append((email, code, link)))
    assert login(client).status_code == 200
    return client, invitations


def seed(engine, *, role=Role.VIEWER, status=UserStatus.ACTIVE, email=None, name="Database Viewer"):
    with Session(engine) as session, session.begin():
        user = User(email=email or f"{uuid4().hex}@example.com", full_name=name, role=role,
            password_hash=HASHER.hash(PASSWORD), status=status,
            email_verified_at=datetime.now(timezone.utc) if status == UserStatus.ACTIVE else None)
        session.add(user); session.flush()
        return str(user.id), user.email


def other_client(client, email):
    other = TestClient(client.app, headers=ORIGIN)
    assert login(other, email=email).status_code == 200
    return other


def test_list_details_search_pagination_and_global_summary_are_real(admin, pg_engine):
    client, _ = admin
    target, _ = seed(pg_engine, role=Role.OPERATOR, name="Real Operator")
    seed(pg_engine, status=UserStatus.PENDING, name="Pending Account")
    seed(pg_engine, status=UserStatus.DISABLED, name="Disabled Account")
    data = client.get(ROOT, params={"page_size": 2}).json()
    assert data["total"] == 4 and len(data["items"]) == 2
    assert data["summary"] == {"total": 4, "active": 2, "pending": 1, "disabled": 1}
    second = client.get(ROOT, params={"page_size": 2, "page": 2}).json()
    assert {u["id"] for u in data["items"]}.isdisjoint(u["id"] for u in second["items"])
    empty = client.get(ROOT, params={"page": 100}).json()
    assert empty["items"] == [] and empty["total"] == 4
    filtered = client.get(ROOT, params={"q": " REAL OPER ", "role": "OPERATOR", "status": "ACTIVE"}).json()
    assert [u["id"] for u in filtered["items"]] == [target] and filtered["total"] == 1
    assert filtered["summary"]["total"] == 4
    assert client.get(ROOT, params={"q": "%"}).json()["total"] == 0  # literal search, not SQL wildcard
    assert client.get(ROOT, params={"q": "' OR 1=1 --"}).json()["items"] == []
    details = client.get(f"{ROOT}/{target}").json()
    assert details["full_name"] == "Real Operator" and details["created_at"] and details["email_verified_at"]
    assert set(details) == {"id", "full_name", "email", "role", "status", "email_verified_at", "last_login_at", "created_at", "updated_at"}
    assert client.get(f"{ROOT}/{uuid4()}").status_code == 404
    for params in [{"role": "OWNER"}, {"status": "VERIFIED"}, {"page": 0}, {"page_size": 101}]:
        assert client.get(ROOT, params=params).status_code == 422
    assert client.get(ROOT).headers["cache-control"] == "no-store"


@pytest.mark.parametrize("role", [Role.VIEWER, Role.OPERATOR])
def test_every_endpoint_rejects_non_admin_even_with_forged_payload(admin, pg_engine, role):
    client, _ = admin
    target, email = seed(pg_engine, role=role)
    other = other_client(client, email)
    try:
        for method, path, body in [("get", "", None), ("get", f"/{target}", None),
                ("post", "", {"full_name": "Forged", "email": "forged@example.com", "password": PASSWORD, "role": "ADMIN"}),
                ("post", f"/{target}", {"full_name": "Forged", "role": "ADMIN"}),
                ("post", f"/{target}/status", {"enabled": False})]:
            response = other.get(ROOT + path) if method == "get" else other.post(ROOT + path, json=body)
            assert response.status_code == 403
    finally:
        other.close()
    with Session(pg_engine) as session:
        assert session.scalar(select(User).where(User.id == target)).role == role
        assert session.scalar(select(User).where(User.email == "forged@example.com")) is None


def test_unauthenticated_origin_and_input_guards(admin):
    client, _ = admin
    anonymous = TestClient(client.app)
    try:
        assert anonymous.get(ROOT).status_code == 401
        assert anonymous.post(ROOT, json={}).status_code == 401
    finally:
        anonymous.close()
    body = {"full_name": "New User", "email": "new@example.com", "password": PASSWORD}
    assert client.post(ROOT, json=body, headers={"Origin": "https://evil.invalid"}).status_code == 403
    for changes in [{"password": "weak"}, {"full_name": " "}, {"email": "invalid"}, {"role": "OWNER"}, {"status": "ACTIVE"}]:
        response = client.post(ROOT, json={**body, **changes})
        assert response.status_code == 422 and PASSWORD not in response.text


def test_create_pending_user_requires_real_email_verification_and_keeps_assigned_role(admin, pg_engine):
    client, invitations = admin
    response = client.post(ROOT, json={"full_name": "Assigned Operator", "email": " Operator@Example.com ", "password": PASSWORD, "role": "OPERATOR"})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["delivery_status"] == "queued" and body["user"]["status"] == "PENDING"
    assert body["user"]["role"] == "OPERATOR" and not body["user"]["email_verified_at"]
    assert PASSWORD not in response.text and "password_hash" not in response.text
    assert len(invitations) == 1
    email, code, link = invitations[0]
    params = parse_qs(urlsplit(link).fragment)
    assert urlsplit(link).path == "/verify-email" and not urlsplit(link).query
    assert params["email"] == ["operator@example.com"] and code not in link
    with Session(pg_engine) as session:
        account = session.scalar(select(User).where(User.email == email))
        assert HASHER.verify(account.password_hash, PASSWORD)
        assert session.scalar(select(AuthAuditLog).where(AuthAuditLog.event == "admin_create_user")).target_user_id == account.id
    other = TestClient(client.app, headers=ORIGIN)
    try:
        assert login(other, email=email).status_code == 401
        assert other.post("/api/auth/verify-email", json={"challenge_id": params["challenge_id"][0], "code": code}).json() == {"verified": True}
        assert other.get("/api/auth/me").status_code == 401
        assert login(other, email=email).json()["role"] == "OPERATOR"
    finally:
        other.close()
    assert client.post(ROOT, json={"full_name": "Duplicate", "email": email, "password": PASSWORD}).status_code in {409, 429}


def test_role_and_status_changes_persist_and_revoke_real_sessions(admin, pg_engine):
    client, _ = admin
    target, email = seed(pg_engine)
    other = other_client(client, email)
    try:
        response = client.post(f"{ROOT}/{target}", json={"full_name": "Changed Name", "role": "OPERATOR"})
        assert response.status_code == 200 and response.json()["full_name"] == "Changed Name"
        assert client.get(f"{ROOT}/{target}").json()["role"] == "OPERATOR"
        assert other.get("/api/auth/me").status_code == 401
        assert login(other, email=email).json()["role"] == "OPERATOR"
        assert client.post(f"{ROOT}/{target}/status", json={"enabled": False}).json()["status"] == "DISABLED"
        assert other.get("/api/auth/me").status_code == 401
        assert login(other, email=email).status_code == 401
        assert client.post(f"{ROOT}/{target}/status", json={"enabled": True}).json()["status"] == "ACTIVE"
        assert login(other, email=email).status_code == 200
    finally:
        other.close()
    pending, _ = seed(pg_engine, status=UserStatus.PENDING)
    assert client.post(f"{ROOT}/{pending}/status", json={"enabled": False}).status_code == 200
    assert client.post(f"{ROOT}/{pending}/status", json={"enabled": True}).json()["status"] == "PENDING"
    assert client.post(f"{ROOT}/{target}", json={"full_name": " ", "role": "VIEWER"}).status_code == 422
    assert client.post(f"{ROOT}/{target}", json={"full_name": "Changed", "role": "VIEWER", "email": "other@example.com"}).status_code == 422
    assert client.post(f"{ROOT}/{target}/status", json={"enabled": "false"}).status_code == 422
    assert client.post(f"{ROOT}/{uuid4()}/status", json={"enabled": False}).status_code == 404
    with Session(pg_engine) as session:
        logs = session.scalars(select(AuthAuditLog).where(AuthAuditLog.event.like("admin_%"))).all()
        assert logs and all(log.user_id and log.target_user_id for log in logs)
        assert PASSWORD not in str([log.context for log in logs])


def test_self_lockout_is_rejected_but_self_name_change_is_allowed(admin):
    client, _ = admin
    own = client.get("/api/auth/me").json()["id"]
    assert client.post(f"{ROOT}/{own}", json={"full_name": "Still Admin", "role": "VIEWER"}).status_code == 409
    assert client.post(f"{ROOT}/{own}/status", json={"enabled": False}).status_code == 409
    assert client.post(f"{ROOT}/{own}", json={"full_name": "New Admin Name", "role": "ADMIN"}).status_code == 200
    assert client.get("/api/auth/me").json()["full_name"] == "New Admin Name"


def test_concurrent_admin_changes_cannot_leave_no_admin(admin, pg_engine):
    client, _ = admin
    first = client.get("/api/auth/me").json()["id"]
    second, email = seed(pg_engine, role=Role.ADMIN)
    other = other_client(client, email)
    try:
        with ThreadPoolExecutor(max_workers=2) as workers:
            tasks = [workers.submit(client.post, f"{ROOT}/{second}/status", json={"enabled": False}),
                     workers.submit(other.post, f"{ROOT}/{first}/status", json={"enabled": False})]
            codes = [task.result().status_code for task in tasks]
        assert codes.count(200) == 1 and any(code in {401, 403} for code in codes)
    finally:
        other.close()
    with Session(pg_engine) as session:
        assert session.scalar(select(func.count()).select_from(User).where(User.role == Role.ADMIN, User.status == UserStatus.ACTIVE)) == 1


def test_create_commit_failure_never_persists_account_or_sends_invitation(admin, pg_engine):
    client, invitations = admin
    def reject(_connection):
        raise SQLAlchemyError("private-commit-error")
    event.listen(pg_engine, "commit", reject)
    try:
        response = client.post(ROOT, json={"full_name": "No Commit", "email": "rollback@example.com", "password": PASSWORD})
    finally:
        event.remove(pg_engine, "commit", reject)
    assert response.status_code == 503 and "private-commit-error" not in response.text and not invitations
    with Session(pg_engine) as session:
        assert session.scalar(select(User).where(User.email == "rollback@example.com")) is None
        assert session.scalar(select(AuthChallenge)) is None


def test_invitation_delivery_failure_invalidates_code_without_activating_user(admin, pg_engine, monkeypatch):
    from app.services.verification_mail import MailUnavailable
    client, _ = admin
    def reject(*args): raise MailUnavailable("private-mail-error")
    monkeypatch.setattr("app.api.registration.send_verification_invitation", reject)
    response = client.post(ROOT, json={"full_name": "Pending", "email": "pending@example.com", "password": PASSWORD})
    assert response.status_code == 201 and response.json()["delivery_status"] == "queued"
    with Session(pg_engine) as session:
        assert session.scalar(select(User).where(User.email == "pending@example.com")).status == UserStatus.PENDING
        assert session.scalar(select(AuthChallenge)).consumed_at


@pytest.mark.parametrize("details", [False, True])
def test_admin_reads_share_one_connection_with_live_authorization(admin, pg_engine, details):
    client, _ = admin
    target, _ = seed(pg_engine)
    checkouts = []
    def checkout(*_args): checkouts.append(True)
    event.listen(pg_engine, "checkout", checkout)
    try:
        path = f"{ROOT}/{target}" if details else ROOT
        assert client.get(path).status_code == 200
        assert len(checkouts) == 1
    finally:
        event.remove(pg_engine, "checkout", checkout)
    # A previous successful read must never cache an Admin authorization decision.
    with Session(pg_engine) as session, session.begin():
        actor = session.scalar(select(User).where(User.email == "admin@example.com"))
        actor.role = Role.VIEWER
    assert client.get(path).status_code == 403


@pytest.mark.parametrize("status_change", [False, True])
def test_account_edit_database_statement_budget_and_returned_values(admin, pg_engine, status_change):
    client, _ = admin
    target, _ = seed(pg_engine)
    statements = []
    def record(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)
    event.listen(pg_engine, "before_cursor_execute", record)
    try:
        path = f"{ROOT}/{target}" + ("/status" if status_change else "")
        payload = {"enabled": False} if status_change else {"full_name": "Updated Immediately", "role": "OPERATOR"}
        response = client.post(path, json=payload)
        assert response.status_code == 200, response.text
        # Covers auth, locked validation and the atomic write. Lock/pool/transaction
        # commands are separate; this budget prevents per-field refresh queries.
        assert len(statements) <= 3
    finally:
        event.remove(pg_engine, "before_cursor_execute", record)
    persisted = client.get(f"{ROOT}/{target}").json()
    assert response.json() == persisted
    assert persisted["status"] == ("DISABLED" if status_change else "ACTIVE")
    assert persisted["role"] == ("VIEWER" if status_change else "OPERATOR")


def test_edit_rechecks_admin_session_after_waiting_for_mutation_lock(admin, pg_engine, monkeypatch):
    import app.api.admin_users as module
    client, _ = admin
    target, _ = seed(pg_engine)
    locks = module.transaction_locks
    def revoke_then_lock(session, *keys):
        with Session(pg_engine) as other, other.begin():
            for token in other.scalars(select(AuthSession)):
                token.revoked_at = datetime.now(timezone.utc)
        locks(session, *keys)
    monkeypatch.setattr(module, "transaction_locks", revoke_then_lock)
    response = client.post(f"{ROOT}/{target}", json={"full_name": "Forbidden", "role": "ADMIN"})
    assert response.status_code == 403
    with Session(pg_engine) as session:
        assert session.get(User, target).role == Role.VIEWER
        assert session.scalar(select(AuthAuditLog).where(AuthAuditLog.event == "admin_update_user")) is None


def test_edit_commit_failure_rolls_back_account_revocations_and_audit(admin, pg_engine):
    client, _ = admin
    target, email = seed(pg_engine)
    other = other_client(client, email)
    def reject(_connection): raise SQLAlchemyError("private-commit-error")
    event.listen(pg_engine, "commit", reject)
    try:
        response = client.post(f"{ROOT}/{target}", json={"full_name": "Not Committed", "role": "OPERATOR"})
    finally:
        event.remove(pg_engine, "commit", reject)
    assert response.status_code == 503 and "private-commit-error" not in response.text
    try:
        assert other.get("/api/auth/me").json()["role"] == "VIEWER"
    finally:
        other.close()
    with Session(pg_engine) as session:
        account = session.get(User, target)
        assert account.role == Role.VIEWER and account.full_name == "Database Viewer"
        assert session.scalar(select(AuthAuditLog).where(AuthAuditLog.event == "admin_update_user")) is None
