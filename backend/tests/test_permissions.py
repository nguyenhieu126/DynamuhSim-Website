"""Exercise real role authorization with real sessions on isolated PostgreSQL."""
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.permissions import Permission, permissions_for, permits
from app.db.models import Role, User
from test_auth import auth_client, pg_engine, login, PASSWORD

EXPECTED = {
    Role.ADMIN: {"view_data", "operate_robot", "edit_settings", "manage_users", "emergency_stop"},
    Role.OPERATOR: {"view_data", "operate_robot", "emergency_stop"},
    Role.VIEWER: {"view_data", "emergency_stop"},
}


@pytest.mark.parametrize("role", list(Role))
def test_login_me_and_api_permissions_match_role_policy(auth_client, pg_engine, role):
    with Session(pg_engine) as session, session.begin():
        session.scalar(select(User)).role = role
    response = login(auth_client)
    assert response.status_code == 200
    assert set(response.json()["permissions"]) == EXPECTED[role]
    assert set(auth_client.get("/api/auth/me").json()["permissions"]) == EXPECTED[role]
    for path in ["/api/settings", "/api/robot/status", "/api/robot/telemetry"]:
        assert auth_client.get(path).status_code == 200
    settings = auth_client.get("/api/settings").json()
    settings["robotName"] = "Admin Changed Name"
    result = auth_client.put("/api/settings", json=settings)
    assert result.status_code == (200 if role == Role.ADMIN else 403)
    assert (auth_client.get("/api/settings").json()["robotName"] == "Admin Changed Name") == (role == Role.ADMIN)
    assert auth_client.get("/api/admin/users").status_code == (200 if role == Role.ADMIN else 403)
    # Authorization never manufactures a control adapter/endpoint.
    for path in ["/api/robot/move", "/api/robot/stop", "/api/cmd_vel", "/api/navigation/goal"]:
        assert auth_client.post(path, json={"vx": 1}).status_code == (423 if path == "/api/navigation/goal" else 404)


def test_unknown_role_denies_permissions_by_default():
    assert permissions_for("OWNER") == []
    assert not permits("OWNER", Permission.MANAGE_USERS)


def test_caller_cannot_supply_permissions_or_a_role_during_login(auth_client):
    for payload in [{"role": "ADMIN"}, {"permissions": ["edit_settings", "manage_users"]}]:
        response = login(auth_client, **payload)
        assert response.status_code == 422 and PASSWORD not in response.text


def test_stale_admin_session_loses_write_permissions_on_next_request(auth_client, pg_engine):
    assert login(auth_client).status_code == 200
    settings = auth_client.get("/api/settings").json()
    # Simulate a role change outside this client; cached UI grants cannot authorize a PUT.
    with Session(pg_engine) as session, session.begin():
        session.scalar(select(User)).role = Role.VIEWER
    assert auth_client.put("/api/settings", json=settings).status_code == 403
    assert auth_client.get("/api/admin/users").status_code == 403
    assert set(auth_client.get("/api/auth/me").json()["permissions"]) == EXPECTED[Role.VIEWER]
