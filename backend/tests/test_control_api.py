import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
from app.core.config import Settings
from app.main import create_app
from app.schemas.robot import Snapshot, RobotStatus, ControlStatus, SensorHealth, Telemetry
from app.api.control import Command, Heartbeat
from app.services.control import OperatorControl
from app.services.providers import JetsonRosProvider
from jetson_bridge.telemetry import TelemetryCache
from jetson_bridge.camera import CameraFrames

from app.api.auth import CurrentUser, require_user
from app.db.models import Role
from uuid import UUID


def account_app(settings):
    app = create_app(settings)
    def account(request: Request):
        request.state.auth_session_expires_at = datetime.now(timezone.utc)+timedelta(hours=1)
        request.state.auth_session_id = UUID("00000000-0000-0000-0000-000000000002")
        return CurrentUser(id=UUID("00000000-0000-0000-0000-000000000001"), full_name="Unit Operator", email="operator@example.com", role=Role.OPERATOR)
    app.dependency_overrides[require_user] = account
    return app



class Bridge:
    def __init__(self): self.calls=[]
    def snapshot(self):
        return Snapshot(source='live',timestamp='2026-11-22T00:00:00+00:00',status=RobotStatus(state='STOPPED',robot='test',hardwareConnected=True),control=ControlStatus(enabled=True,ready=True))
    def control_snapshot(self):
        return self.snapshot()
    def request(self,path,method='GET',body=None):
        self.calls.append((path,body))
        return {'lease':'l'*48} if path=='/control/claim' else {'accepted':True}
    def stop(self):
        self.calls.append(('/control/stop',None))
        return {'requested':True,'acknowledged':False,'simulated':False,'message':'Physical STOP unconfirmed'}


@pytest.fixture
def client(tmp_path):
    # Real clock: a lease long enough that a busy test machine cannot expire it between requests.
    settings=Settings(robot_provider='jetson_ros',enable_live_control=True,secure_cookies=False,settings_file=tmp_path/'test.json',
                      control_lease_ms=900,control_sensor_ttl_ms=500)
    app=account_app(settings); bridge=Bridge()
    app.state.control.bridge=bridge
    return TestClient(app),bridge


def auth(client):
    client.cookies.set('pbl6_session','a'*43)
    result=client.post('/api/control/session',headers={'Origin':'http://localhost:8080'})
    assert result.status_code==200
    assert 'HttpOnly' in result.headers['set-cookie'] and 'SameSite=strict' in result.headers['set-cookie']
    return {'X-CSRF-Token':result.json()['csrf']}


def test_auth_csrf_origin_and_secret_isolation(client):
    client,bridge=client
    assert client.post('/api/control/claim',json={'source':'manual'}).status_code==401
    assert client.post('/api/control/session').status_code==403
    assert client.post('/api/control/session',headers={'Origin':'https://evil.invalid'}).status_code==403
    headers=auth(client)
    assert client.post('/api/control/claim',json={'source':'manual'}).status_code==401
    assert client.post('/api/control/claim',headers={**headers,'Origin':'https://evil.invalid'},json={'source':'manual'}).status_code==403
    assert client.post('/api/control/claim',headers=headers,json={'source':'manual'}).status_code==200
    assert headers['X-CSRF-Token'] not in client.get('/api/robot/diagnostics').text
    assert len([c for c in bridge.calls if c[0]=='/control/claim'])==1


def test_commands_deadlines_sequence_and_stop_priority(client):
    client,bridge=client;headers=auth(client)
    assert client.post('/api/control/claim',headers=headers,json={'source':'manual'}).status_code==200
    body={'sequence':1,'issuedAtMs':time.time()*1000,'vx':.05,'vy':0.,'wz':0.}
    assert client.post('/api/control/command',headers=headers,json=body).status_code==200
    assert bridge.calls[-1][1]['expiresAtMs']==body['issuedAtMs']+900
    assert 'lease' not in client.post('/api/control/claim',headers=headers,json={'source':'manual'}).json()
    assert client.post('/api/control/command',headers=headers,json=body).status_code==200
    assert client.post('/api/control/command',headers=headers,json=body).status_code==409
    stop=client.post('/api/control/stop').json()
    assert stop['requested'] and not stop['acknowledged']
    assert client.post('/api/control/command',headers=headers,json={**body,'sequence':2}).status_code==409


def test_native_control_session_uses_bearer_without_browser_cookies(client):
    client, bridge = client
    account = {"X-PBL6-Client": "native", "Authorization": "Bearer " + "a" * 43}
    login = client.post("/api/control/session", headers=account)
    assert login.status_code == 200
    assert "set-cookie" not in login.headers
    headers = {**account, "X-PBL6-Control-Session": login.json()["controlSession"],
               "X-CSRF-Token": login.json()["csrf"]}
    assert client.post("/api/control/claim", headers=headers, json={"source": "manual"}).status_code == 200
    body = {"sequence": 1, "issuedAtMs": time.time() * 1000}
    assert client.post("/api/control/heartbeat", headers=headers, json=body).status_code == 200
    wrong = {**headers, "Authorization": "Bearer " + "b" * 43}
    assert client.post("/api/control/release", headers=wrong).status_code == 401
    assert client.post("/api/control/release", headers=headers).status_code == 200
    assert bridge.calls[-1][0] == "/control/stop"


def test_stale_malformed_and_default_gate(client,tmp_path):
    client,_=client;headers=auth(client)
    assert client.post('/api/control/command',headers=headers,json={'sequence':1,'issuedAtMs':time.time()*1000,'vx':'nan','vy':0,'wz':0}).status_code==422
    assert client.post('/api/control/command',headers=headers,json={'sequence':True,'issuedAtMs':time.time()*1000,'vx':0,'vy':0,'wz':0}).status_code==422
    client.post('/api/control/claim',headers=headers,json={'source':'manual'})
    body={'sequence':1,'issuedAtMs':(time.time()-1)*1000,'vx':.05,'vy':0.,'wz':0.}
    assert client.post('/api/control/command',headers=headers,json=body).status_code==422
    default=TestClient(account_app(Settings(secure_cookies=False,settings_file=tmp_path/'default.json')))
    assert default.post('/api/control/claim',headers=auth(default),json={'source':'manual'}).status_code==423


def test_manual_heartbeat_rejects_aged_imu_snapshot(client, monkeypatch):
    client, bridge = client
    control = client.app.state.control
    elapsed = 0.0
    provider = JetsonRosProvider(control.settings, clock=lambda: elapsed)
    provider.latest = bridge.snapshot()
    provider.latest.sensors["imu"] = SensorHealth(valid=True, ageMs=400)
    monkeypatch.setattr(bridge, "snapshot", provider.snapshot)
    headers = auth(client)
    assert client.post("/api/control/claim", headers=headers, json={"source": "manual"}).status_code == 200
    assert client.post("/api/control/heartbeat", headers=headers, json={
        "sequence": 1, "issuedAtMs": time.time() * 1000,
    }).status_code == 200

    elapsed = 0.12
    denied = client.post("/api/control/heartbeat", headers=headers, json={
        "sequence": 2, "issuedAtMs": time.time() * 1000,
    })
    assert denied.status_code == 423
    assert denied.json()["detail"] == "Control not ready: imu: Stale data"
    assert [path for path, _ in bridge.calls].count("/control/heartbeat") == 1


def test_backend_independent_watchdog_and_session_expiry():
    class Clock:
        value=100.
        def __call__(self):return self.value
    clock=Clock();bridge=Bridge()
    c=OperatorControl(Settings(robot_provider='jetson_ros',enable_live_control=True,control_lease_ms=200),bridge,clock=clock)
    session,csrf=c.login()
    c.claim(session,'manual')
    clock.value+=.21;c.expire()
    assert c.lease is None and bridge.calls[-1][0]=='/control/stop'
    clock.value+=300
    req=NS(cookies={'pbl6_operator':session},headers={'x-csrf-token':csrf})
    with pytest.raises(HTTPException):c.authorize(req)


def test_missing_camera_and_bounded_latest_worker():
    cache=TelemetryCache();cache.ros_ok=True
    frames=CameraFrames(cache,encoder=lambda msg,key:b'\xff\xd8fake-jpeg')
    class Msg:
        width=1;height=1;step=3;data=b'abc'
        header=NS(stamp=NS(sec=int(time.time()),nanosec=int((time.time()%1)*1e9)))
    for _ in range(50):frames.submit('rgb',Msg())
    assert len(frames.pending)==1
    frames.start()
    try:
        for _ in range(30):
            if frames.read('rgb'):break
            time.sleep(.02)
        assert frames.read('rgb').startswith(b'\xff\xd8')
        assert cache.snapshot().telemetry.camera.rgb
        cache.invalidate('rgb','Disconnected')
        assert frames.read('rgb') is None
    finally:frames.close()


def test_nav_goal_race_cancels_instead_of_resuming(monkeypatch):
    import sys
    from dynamuhsim_control.arbiter import Arbiter
    from jetson_bridge.navigation import NavigationAdapter
    class Goal:
        def __init__(self):
            self.pose=NS(header=NS(frame_id='',stamp=None),pose=NS(position=NS(x=0.,y=0.),orientation=NS(z=0.,w=1.)))
    monkeypatch.setitem(sys.modules,'nav2_msgs.action',NS(NavigateToPose=NS(Goal=Goal)))
    class Future:
        def __init__(self):self.callbacks=[];self.value=None
        def add_done_callback(self,f):self.callbacks.append(f)
        def result(self):return self.value
        def complete(self,value):
            self.value=value
            for f in self.callbacks:f(self)
    class Client:
        def __init__(self):self.future=Future();self.sent=[]
        def server_is_ready(self):return True
        def send_goal_async(self,goal,feedback_callback):self.sent.append(goal);return self.future
    policy=Arbiter(enabled=True);policy.connectivity(True);lease=policy.claim('autonomous')
    cache=NS(snapshot=lambda:NS(telemetry=NS(navigation=NS(goalSubmissionEnabled=True))),navigation_result=None,invalidate=lambda *a:None)
    client=Client();node=NS(nav_client=client,get_clock=lambda:NS(now=lambda:NS(to_msg=lambda:None)))
    adapter=NavigationAdapter(node,cache,policy,enabled=True)
    with pytest.raises(PermissionError):
        adapter.submit("foreign-lease", 1, 2, 90)
    assert client.sent == []
    adapter.submit(lease,1,2,90)
    assert len(client.sent)==1 and not policy.auto_authorized
    policy.stop('Operator STOP during goal acceptance')
    calls=[]
    class Handle:
        accepted=True
        def get_result_async(self):self.result=Future();return self.result
        def cancel_goal_async(self):calls.append('cancel');return Future()
    handle=Handle();client.future.complete(handle)
    assert calls==['cancel'] and not policy.auto_authorized and policy.output()==(0,0,0)
    handle.result.complete(NS(status=5))
    assert adapter.handle is None and cache.navigation_result=='Canceled'


def test_bridge_rejects_activation_without_operator_acceptance(monkeypatch):
    from jetson_bridge.service import create_app as bridge_app
    monkeypatch.setenv('PBL6_ENABLE_LIVE_CONTROL','true')
    monkeypatch.setenv('PBL6_SAFETY_ACCEPTED','false')
    with pytest.raises(ValueError,match='safety acceptance'):
        bridge_app(token='test-only-token-xxxxxxxxxxxxxxxxxxxxxxx')


def test_stop_zero_evidence_must_be_generated_after_request():
    from dynamuhsim_control.arbiter import Arbiter
    from jetson_bridge.runtime import ControlRuntime
    cache=TelemetryCache();runtime=ControlRuntime(cache)
    policy=Arbiter(enabled=True);runtime.node=NS(policy=policy)
    runtime.stop()
    pwm={'applied_pwm_'+w:'0' for w in ('FL','FR','RL','RR')}
    # A delayed old diagnostic must not confirm the latest request.
    cache.samples['diagnostics']=(pwm,runtime.stop_at+.01,0.,runtime.stop_wall-1,'ros')
    runtime.sync();assert not cache.control.outputZeroObserved
    cache.samples['diagnostics']=(pwm,runtime.stop_at+.01,0.,runtime.stop_wall+.01,'ros')
    runtime.sync();assert cache.control.outputZeroObserved
    assert not cache.control.physicalStopConfirmed


def test_runtime_exposes_sensor_blocker_and_keeps_operator_stop_reason():
    from dynamuhsim_control.arbiter import Arbiter
    from jetson_bridge.runtime import ControlRuntime
    cache=TelemetryCache()
    cache.ros_ok=True
    policy=Arbiter(enabled=True)
    runtime=ControlRuntime(cache)
    runtime.node=NS(policy=policy)
    cache.invalidate('imu','IMU not initialized')
    runtime.navigation=NS(pending=False, handle=None, cancel=lambda:policy.stop('Navigation cancellation requested'))
    runtime.stop()
    assert 'imu: IMU not initialized' in cache.control.reason
    assert policy.status()['reason']=='Operator STOP requested'
    assert not cache.control.ready
    assert not cache.control.physicalStopConfirmed


def test_native_claim_preserves_current_web_owner(client):
    client, bridge = client
    # This test exercises competing clients, not the 200 ms deadline.
    client.app.state.control.clock = lambda: 10.
    web_headers = auth(client)
    assert client.post('/api/control/claim', headers=web_headers, json={'source': 'manual'}).status_code == 200
    native = {'X-PBL6-Client': 'native', 'Authorization': 'Bearer ' + 'a' * 43}
    native_client = TestClient(client.app)
    session = native_client.post('/api/control/session', headers=native).json()
    native.update({'X-PBL6-Control-Session': session['controlSession'], 'X-CSRF-Token': session['csrf']})
    assert native_client.post('/api/control/claim', headers=native, json={'source': 'manual'}).status_code == 409
    assert native_client.post('/api/control/release', headers=native).status_code == 200
    assert client.post('/api/control/heartbeat', headers=web_headers, json={
        'sequence': 1, 'issuedAtMs': time.time() * 1000,
    }).status_code == 200
    assert [path for path, _ in bridge.calls].count('/control/claim') == 1


def test_manual_owner_cannot_send_or_cancel_goal(client):
    client, bridge = client
    client.app.state.control.settings.enable_navigation = True
    headers = auth(client)
    assert client.post('/api/control/claim', headers=headers, json={'source': 'manual'}).status_code == 200
    assert client.post('/api/control/goal', headers=headers, json={'x': 1, 'y': 2, 'yaw': 0}).status_code == 409
    assert client.post('/api/control/cancel-goal', headers=headers).status_code == 409
    assert [path for path, _ in bridge.calls] == ['/control/claim']


def test_auto_acquire_requires_navigation_readiness(client):
    client, bridge = client
    client.app.state.control.settings.enable_navigation = True
    headers = auth(client)
    assert client.post('/api/control/claim', headers=headers, json={'source': 'autonomous'}).status_code == 423
    assert bridge.calls == []


def test_auto_acquire_goal_cancel_and_manual_conflict(client, monkeypatch):
    from app.schemas.robot import Navigation

    client, bridge = client
    control = client.app.state.control
    control.settings.enable_navigation = True
    original = bridge.snapshot

    def snapshot():
        snap = original()
        snap.telemetry = Telemetry(navigation=Navigation(
            acquireEnabled=control.source is None,
            goalSubmissionEnabled=control.source == 'autonomous',
        ))
        return snap

    monkeypatch.setattr(bridge, 'snapshot', snapshot)
    headers = auth(client)
    assert client.post('/api/control/claim', headers=headers, json={'source': 'autonomous'}).status_code == 200
    command = {'sequence': 1, 'issuedAtMs': time.time() * 1000, 'vx': .05, 'vy': 0., 'wz': 0.}
    assert client.post('/api/control/command', headers=headers, json=command).status_code == 409
    assert client.post('/api/control/heartbeat', headers=headers, json={
        'sequence': 1, 'issuedAtMs': time.time() * 1000,
    }).status_code == 200
    assert client.post('/api/control/goal', headers=headers, json={'x': 1, 'y': 2, 'yaw': 30}).status_code == 200
    assert client.post('/api/control/cancel-goal', headers=headers).status_code == 200
    assert [path for path, _ in bridge.calls] == ['/control/claim', '/control/heartbeat', '/navigation/goal', '/control/stop']
    assert control.owner is None


def test_heartbeat_reports_known_jetson_rejection_without_leaking_other_details(client, monkeypatch, caplog):
    from io import BytesIO
    import json
    from urllib.error import HTTPError

    client, bridge = client
    original = bridge.request
    detail = 'Control dead-man expired'

    def request(path, method='GET', body=None):
        if path == '/control/heartbeat':
            data = BytesIO(json.dumps({'detail': detail}).encode())
            raise HTTPError('http://jetson/control/heartbeat', 423, 'Locked', {}, data)
        return original(path, method, body)

    monkeypatch.setattr(bridge, 'request', request)
    headers = auth(client)
    for expected in ('Control dead-man expired', 'Jetson reports control locked or ownership expired'):
        assert client.post('/api/control/claim', headers=headers, json={'source': 'manual'}).status_code == 200
        reply = client.post('/api/control/heartbeat', headers=headers, json={
            'sequence': 1, 'issuedAtMs': time.time() * 1000,
        })
        assert reply.status_code == 423
        assert reply.json()['detail'] == expected
        detail = 'private upstream response content'
    assert 'Jetson rejected control heartbeat' in caplog.text
    assert 'private upstream response content' not in caplog.text


def test_bridge_reports_dead_man_expiry_on_heartbeat():
    from dynamuhsim_control.arbiter import Arbiter
    from jetson_bridge.runtime import ControlRuntime

    now = 10.
    policy = Arbiter(enabled=True, clock=lambda: now)
    policy.connectivity(True)
    lease = policy.claim('manual')
    runtime = ControlRuntime(TelemetryCache())
    runtime.node = NS(policy=policy)
    now += .21
    with pytest.raises(PermissionError, match='Control dead-man expired'):
        runtime.command(NS(lease=lease, expiresAtMs=time.time() * 1000 + 100, sequence=1), heartbeat=True)
    assert policy.output() == (0., 0., 0.)


def test_heartbeat_uses_freshness_gate_without_copying_map(client, monkeypatch):
    client, bridge = client
    control = client.app.state.control
    headers = auth(client)
    assert client.post('/api/control/claim', headers=headers, json={'source': 'manual'}).status_code == 200
    mock = JetsonRosProvider(control.settings)
    mock.latest, mock.received = bridge.snapshot(), mock.clock()
    for name in ('diagnostics', 'imu', 'encoders'):
        mock.latest.sensors[name] = SensorHealth(valid=True, ageMs=20.)
    mock.request, mock.stop = bridge.request, bridge.stop

    def fail_on_full_snapshot():
        raise AssertionError("Heartbeat copied the full telemetry snapshot")

    monkeypatch.setattr(mock, 'snapshot', fail_on_full_snapshot)
    control.bridge = mock
    result = client.post('/api/control/heartbeat', headers=headers, json={
        'sequence': 1, 'issuedAtMs': time.time() * 1000,
    })
    assert result.status_code == 200
    assert bridge.calls[-1][0] == '/control/heartbeat'
    mock.received -= .49
    stale = client.post('/api/control/heartbeat', headers=headers, json={
        'sequence': 2, 'issuedAtMs': time.time() * 1000,
    })
    assert stale.status_code == 423
    assert stale.json()['detail'] == 'Control not ready: imu: Stale data; encoders: Stale data'
    assert [path for path, _ in bridge.calls].count('/control/heartbeat') == 1
    assert mock.latest.sensors['imu'].ageMs == 20.


def test_control_deadline_uses_jetson_clock_with_transport_age():
    from dynamuhsim_control.arbiter import Arbiter
    from jetson_bridge.runtime import ControlRuntime

    backend_now, jetson_now = 20., 500.
    backend_wall = 2000.
    policy = Arbiter(enabled=True, clock=lambda: jetson_now)
    policy.connectivity(True)
    runtime = ControlRuntime(TelemetryCache())
    runtime.node = NS(policy=policy)

    class Link(Bridge):
        def request(self, path, method='GET', body=None):
            nonlocal backend_now, jetson_now, backend_wall
            if path == '/control/claim':
                result = runtime.claim(body['source'])
                jetson_now += .030
                backend_now += .030
                backend_wall += .030
                return result
            jetson_now += .025
            backend_now += .025
            backend_wall += .025
            self.calls.append((path, body))
            return runtime.command(NS(**body), heartbeat=True)

    bridge = Link()
    control = OperatorControl(Settings(robot_provider='jetson_ros', enable_live_control=True), bridge,
                              clock=lambda: backend_now, wall=lambda: backend_wall)
    ack = control.claim('operator', 'manual')
    assert ack['backendTimeMs'] == pytest.approx(2_000_030)
    backend_now += .040
    jetson_now += .040
    backend_wall += .040
    control.command('operator', Heartbeat(sequence=1, issuedAtMs=backend_wall*1000 - 20), heartbeat=True)
    payload = bridge.calls[-1][1]
    assert payload['expiresAtMonotonicMs'] == pytest.approx(500_219.92, abs=.001)
    assert policy.deadline == pytest.approx(500.21992, abs=.000001)

    # A packet received after the translated deadline cannot renew a live lease.
    with pytest.raises(ValueError, match='Stale/future command deadline'):
        runtime.command(NS(lease=payload['lease'], sequence=2, expiresAtMonotonicMs=jetson_now*1000 - 1),
                        heartbeat=True)
    assert policy.output() == (0., 0., 0.)


def test_backend_preserves_known_deadline_error(client, monkeypatch):
    from io import BytesIO
    from urllib.error import HTTPError

    client, bridge = client
    original = bridge.request

    def request(path, method='GET', body=None):
        if path == '/control/heartbeat':
            raise HTTPError('http://jetson/control/heartbeat', 422, 'Invalid', {},
                            BytesIO(b'{"detail":"Stale/future command deadline"}'))
        return original(path, method, body)

    monkeypatch.setattr(bridge, 'request', request)
    headers = auth(client)
    assert client.post('/api/control/claim', headers=headers, json={'source': 'manual'}).status_code == 200
    result = client.post('/api/control/heartbeat', headers=headers, json={'sequence': 1, 'issuedAtMs': time.time()*1000})
    assert result.status_code == 422
    assert result.json()['detail'] == 'Stale/future command deadline'


def test_manual_hold_release_expiry_through_backend_and_jetson(client, monkeypatch):
    from io import BytesIO
    from urllib.error import HTTPError
    from dynamuhsim_control.arbiter import Arbiter
    from jetson_bridge.runtime import ControlRuntime
    from jetson_bridge.service import create_app as bridge_app

    fake_time = 20.
    policy = Arbiter(enabled=True, clock=lambda: fake_time + 400)
    policy.connectivity(True)
    runtime = ControlRuntime(TelemetryCache())
    runtime.node = NS(policy=policy)
    token = 'in-process-mock-jetson-service-token'
    monkeypatch.setenv('PBL6_ENABLE_LIVE_CONTROL', 'false')
    jetson = TestClient(bridge_app(token=token, runtime=runtime),
                        headers={'Authorization': 'Bearer ' + token})

    class JetsonLink(Bridge):
        def request(self, path, method='GET', body=None):
            response = jetson.request(method, path, json=body)
            if response.status_code >= 400:
                raise HTTPError(path, response.status_code, 'Rejected', {}, BytesIO(response.content))
            return response.json()

        def stop(self):
            return self.request('/control/stop', method='POST')

    web, _ = client
    control = web.app.state.control
    control.bridge = JetsonLink()
    control.clock = lambda: fake_time
    control.wall = lambda: fake_time + 10_000
    headers = auth(web)

    def post(path, **body):
        return web.post('/api/control/' + path, headers=headers, json=body)

    def send(path, seq, **body):
        return post(path, sequence=seq, issuedAtMs=control.wall()*1000 - 5., controlId=control_id, **body)

    claim = post('claim', source='manual', parallelFrames=True)
    assert claim.status_code == 200 and 'lease' not in claim.json()
    control_id = claim.json()['controlId']
    assert policy.output() == (0., 0., 0.)
    fake_time += .05
    assert send('heartbeat', 1).status_code == 200
    assert policy.output() == (0., 0., 0.)
    motion = {'vx': .08, 'vy': 0., 'wz': 0.}
    assert send('command', 2, **motion).status_code == 200
    assert policy.output() == (.08, 0., 0.)
    assert send('heartbeat', 1).json() == {'accepted': False, 'superseded': True}
    fake_time += .075
    assert send('command', 3, **motion).status_code == 200

    previous_lease = policy.lease
    assert post('release').status_code == 200
    assert policy.output() == (0., 0., 0.)
    late = jetson.post('/control/command', json={
        'lease': previous_lease, 'sequence': 4,
        'expiresAtMonotonicMs': policy.clock()*1000 + 100., **motion,
    })
    assert late.status_code == 423 and policy.output() == (0., 0., 0.)

    next_claim = post('claim', source='manual', parallelFrames=True)
    assert next_claim.status_code == 200
    assert policy.output() == (0., 0., 0.)
    assert send('command', 4, **motion).status_code == 409
    control_id = next_claim.json()['controlId']
    assert send('command', 1, **motion).status_code == 200
    assert policy.output() == (.08, 0., 0.)
    fake_time += .201
    assert policy.output() == (0., 0., 0.)
    control.expire()
    assert control.owner is None
    assert send('command', 2, **motion).status_code == 409


def test_slow_heartbeat_response_does_not_shorten_the_next_lease():
    from dynamuhsim_control.arbiter import Arbiter
    from jetson_bridge.runtime import ControlRuntime

    elapsed = 0.
    policy = Arbiter(enabled=True, clock=lambda: 500. + elapsed)
    policy.connectivity(True)
    runtime = ControlRuntime(TelemetryCache())
    runtime.node = NS(policy=policy)
    accepted_deadlines = []

    class DelayedLink(Bridge):
        def request(self, path, method='GET', body=None):
            nonlocal elapsed
            if path == '/control/claim':
                result = runtime.claim(body['source'])
                elapsed += .01
                return result
            seq = body['sequence']
            elapsed += .030 if seq == 3 else .010
            result = runtime.command(NS(**body), heartbeat=True)
            accepted_deadlines.append(policy.deadline)
            elapsed += .100 if seq == 1 else .005
            return result

    control = OperatorControl(Settings(robot_provider='jetson_ros', enable_live_control=True), DelayedLink(),
                              clock=lambda: 20. + elapsed, wall=lambda: 10000. + elapsed)
    control.claim('operator', 'manual')
    for seq, send_at in ((1, .030), (2, .140), (3, .215)):
        assert elapsed <= send_at + .000001
        elapsed = send_at
        control.command('operator', Heartbeat(sequence=seq, issuedAtMs=control.wall()*1000 - 5.), heartbeat=True)
        assert accepted_deadlines[-1] <= 500. + send_at + .195
    assert policy.lease is not None
    assert policy.output() == (0., 0., 0.)


def test_negotiated_heartbeat_discards_old_frames_without_revoking_owner(client, monkeypatch):
    client, bridge = client
    original = bridge.request
    def request(path, method='GET', body=None):
        result = original(path, method=method, body=body)
        if path == '/control/claim':
            result.update(orderedFrames=True, jetsonMonotonicMs=10_000.)
        return result
    monkeypatch.setattr(bridge, 'request', request)
    headers = auth(client)
    claim = client.post('/api/control/claim', headers=headers, json={'source': 'manual', 'parallelFrames': True})
    assert claim.status_code == 200
    control_id = claim.json()['controlId']
    def send(sequence, identifier):
        return client.post('/api/control/heartbeat', headers=headers, json={
            'sequence': sequence, 'issuedAtMs': time.time()*1000, 'controlId': identifier,
        })
    assert send(2, control_id).status_code == 200
    assert send(1, control_id).json() == {'accepted': False, 'superseded': True}
    assert send(3, 'x' * 32).status_code == 409
    assert send(3, control_id).status_code == 200
    assert [body['sequence'] for path, body in bridge.calls if path == '/control/heartbeat'] == [2, 3]
    assert all(body['dropSuperseded'] for path, body in bridge.calls if path == '/control/heartbeat')


def test_bridge_ignores_superseded_frame_on_the_same_live_lease():
    from dynamuhsim_control.arbiter import Arbiter
    from jetson_bridge.runtime import ControlRuntime

    policy = Arbiter(enabled=True)
    policy.connectivity(True)
    runtime = ControlRuntime(TelemetryCache())
    runtime.node = NS(policy=policy)
    lease = runtime.claim('manual')['lease']
    deadline = policy.clock()*1000 + 150
    assert runtime.command(NS(lease=lease, sequence=2, expiresAtMonotonicMs=deadline,
                              dropSuperseded=True), heartbeat=True)['accepted']
    previous_deadline = policy.deadline
    result = runtime.command(NS(lease=lease, sequence=1, expiresAtMonotonicMs=1,
                                dropSuperseded=True), heartbeat=True)
    assert result == {'accepted': False, 'superseded': True}
    assert policy.lease == lease and policy.deadline == previous_deadline


def test_operator_cookie_outlives_five_minutes_while_server_enforces_idle_limit(client):
    browser, _ = client
    browser.cookies.set('pbl6_session', 'a'*43)
    result = browser.post('/api/control/session', headers={'Origin': 'http://localhost:8080'})
    assert 'max-age' not in result.headers['set-cookie'].lower()
    headers = {'X-CSRF-Token': result.json()['csrf']}
    control = browser.app.state.control
    now = [control.clock()]
    control.clock = lambda: now[0]
    for _ in range(3):  # 12 minutes of use, each step under the 5-minute idle limit
        now[0] += 240
        assert browser.post('/api/control/release', headers=headers).status_code == 200
    now[0] += 301
    assert browser.post('/api/control/release', headers=headers).status_code == 401


@pytest.mark.parametrize('outcome', ['Succeeded', 'Aborted (Nav2 error 105)'])
def test_finished_navigation_ends_heartbeats_without_error_or_stop(client, monkeypatch, outcome):
    from app.schemas.robot import Navigation
    browser, bridge = client
    control = browser.app.state.control
    control.settings.enable_navigation = True
    original_snapshot, original = bridge.snapshot, bridge.request

    def snapshot():
        snap = original_snapshot()
        snap.telemetry = Telemetry(navigation=Navigation(acquireEnabled=True, goalSubmissionEnabled=True))
        return snap

    def request(path, method='GET', body=None):
        result = original(path, method=method, body=body)
        if path == '/control/heartbeat':
            return {'accepted': False, 'ended': True, 'navigationResult': outcome,
                    'reason': 'Navigation finished; fresh ownership required'}
        return result
    monkeypatch.setattr(bridge, 'snapshot', snapshot)
    monkeypatch.setattr(bridge, 'request', request)
    headers = auth(browser)
    assert browser.post('/api/control/claim', headers=headers, json={'source': 'autonomous'}).status_code == 200
    for sequence in (1, 2):  # the second one was already in flight
        reply = browser.post('/api/control/heartbeat', headers=headers,
                             json={'sequence': sequence, 'issuedAtMs': time.time()*1000})
        assert reply.status_code == 200
        assert reply.json()['ended'] is True and reply.json()['navigationResult'] == outcome
    assert control.owner is None and control.lease is None
    assert [path for path, _ in bridge.calls] == ['/control/claim', '/control/heartbeat']
    assert browser.post('/api/control/goal', headers=headers, json={'x': 1, 'y': 2, 'yaw': 0}).status_code == 409
    assert browser.post('/api/control/claim', headers=headers, json={'source': 'autonomous'}).status_code == 200
