"""Account RBAC plus operator leases. Local PostgreSQL and fake bridge only."""
import time

import pytest
from fastapi.testclient import TestClient
from app.core.config import Settings
from app.services.control import OperatorControl
from app.db.models import Role
from test_auth import auth_client, pg_engine, login, PASSWORD, ORIGIN
from test_admin_users import seed
from test_control_api import Bridge


@pytest.fixture
def merged(auth_client):
    class Clock:
        value = 100.
        def __call__(self): return self.value
    clock = Clock()
    bridge = Bridge()
    auth_client.app.state.settings.secure_cookies = False
    auth_client.app.state.control = OperatorControl(Settings(_env_file=None, robot_provider='jetson_ros', enable_live_control=True), bridge, clock=clock)
    return auth_client, bridge, clock


def operator_login(client):
    response = client.post('/api/control/session', headers=ORIGIN)
    assert response.status_code == 200, response.text
    return {'X-CSRF-Token': response.json()['csrf']}


def test_control_session_requires_account_authentication(merged):
    client, bridge, _ = merged
    assert client.post('/api/control/session', headers=ORIGIN).status_code == 401
    assert client.post('/api/control/claim', json={'source':'manual'}).status_code == 401
    assert not bridge.calls


def test_viewer_cannot_authenticate_claim_command_or_submit_goal(merged, pg_engine):
    client, bridge, _ = merged
    _, email = seed(pg_engine, role=Role.VIEWER)
    with TestClient(client.app, headers=ORIGIN) as viewer:
        assert login(viewer, email=email).status_code == 200
        assert viewer.post('/api/control/session', headers=ORIGIN).status_code == 403
        for path, body in [('/claim',{'source':'manual'}),('/command',{'sequence':1,'issuedAtMs':time.time()*1000,'vx':0.,'vy':0.,'wz':0.}),('/goal',{'x':0.,'y':0.,'yaw':0.})]:
            assert viewer.post('/api/control'+path,json=body).status_code == (401 if path == '/command' else 403)
        assert viewer.post('/api/control/stop').json()['acknowledged'] is False
    assert not any(path in {'/control/claim','/control/command','/navigation/goal'} for path,_ in bridge.calls)


def test_operator_account_needs_control_session_and_lease_and_logout_releases_owner(merged, pg_engine):
    client, bridge, _ = merged
    _, email = seed(pg_engine, role=Role.OPERATOR)
    with TestClient(client.app, headers=ORIGIN) as operator:
        assert login(operator,email=email).status_code == 200
        assert operator.post('/api/control/claim',json={'source':'manual'}).status_code == 401
        headers=operator_login(operator)
        assert operator.post('/api/control/claim',headers=headers,json={'source':'manual'}).status_code == 200
        assert operator.post('/api/control/command',headers=headers,json={'sequence':1,'issuedAtMs':time.time()*1000,'vx':.05,'vy':0.,'wz':0.}).status_code == 200
        assert operator.post('/api/auth/logout',json={}).status_code == 204
        assert client.app.state.control.owner is None and client.app.state.control.lease is None
        assert bridge.calls[-1][0] == '/control/stop'
        assert operator.post('/api/control/command',headers=headers,json={'sequence':2,'issuedAtMs':time.time()*1000,'vx':.05,'vy':0.,'wz':0.}).status_code == 401


def test_operator_cookie_cannot_be_reused_by_a_different_account_session(merged, pg_engine):
    client, _, _ = merged
    assert login(client).status_code == 200
    headers=operator_login(client)
    cookie=client.cookies.get('pbl6_operator')
    _, email=seed(pg_engine,role=Role.OPERATOR)
    with TestClient(client.app,headers=ORIGIN) as other:
        assert login(other,email=email).status_code == 200
        other.cookies.set('pbl6_operator',cookie)
        assert other.post('/api/control/claim',headers=headers,json={'source':'manual'}).status_code == 401


def test_admin_revocation_stops_heartbeats_and_original_watchdog_expires(merged,pg_engine):
    client, bridge, clock=merged
    user_id,email=seed(pg_engine,role=Role.OPERATOR)
    assert login(client).status_code == 200
    with TestClient(client.app,headers=ORIGIN) as operator:
        assert login(operator,email=email).status_code == 200
        headers=operator_login(operator)
        assert operator.post('/api/control/claim',headers=headers,json={'source':'manual'}).status_code == 200
        assert client.post('/api/admin/users/'+user_id+'/status',json={'enabled':False}).status_code == 200
        assert operator.post('/api/control/heartbeat',headers=headers,json={'sequence':1,'issuedAtMs':time.time()*1000}).status_code == 401
        clock.value+=.21
        client.app.state.control.expire()
        assert client.app.state.control.lease is None and bridge.calls[-1][0] == '/control/stop'


def test_motion_grant_refresh_observes_external_db_revocation(merged,pg_engine):
    from app.api.auth import COOKIE,digest
    from app.db.models import AuthSession
    from sqlalchemy import update
    from sqlalchemy.orm import Session
    from datetime import datetime,timezone
    client,bridge,_=merged
    assert login(client).status_code==200
    headers=operator_login(client)
    assert client.post('/api/control/claim',headers=headers,json={'source':'manual'}).status_code==200
    control=client.app.state.control
    key=client.cookies.get('pbl6_operator')
    token_hash=digest(client.cookies.get(COOKIE))
    control.authority.grants[key].fresh_until=time.monotonic()+.01
    control.refresh_authority(client.app.state.database)
    assert control.authority.valid(key,token_hash)
    with Session(pg_engine) as session,session.begin():
        session.execute(update(AuthSession).where(AuthSession.token_hash==token_hash).values(revoked_at=datetime.now(timezone.utc)))
    control.refresh_authority(client.app.state.database)
    assert not control.authority.valid(key,token_hash)
    assert control.lease is None and bridge.calls[-1][0]=='/control/stop'
