import math
from types import SimpleNamespace as NS
from pathlib import Path
import ast

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.services.providers import JetsonRosProvider
from jetson_bridge.telemetry import TelemetryCache, JOINTS
from jetson_bridge.service import create_app as bridge_app


class Clock:
    def __init__(self):
        self.value = 100.

    def __call__(self):
        return self.value


def v(x=0., y=0., z=0.):
    return NS(x=x, y=y, z=z)


def stamp():
    return NS(sec=1700000000, nanosec=0)


def header(frame=""):
    return NS(stamp=stamp(), frame_id=frame)


def diagnostic(agent="true", encoder="ready", pwm="0"):
    values = {"agent_connected": agent, "encoder_available": encoder, "imu_initialized": "true",
              "applied_pwm_FL": pwm, "applied_pwm_FR": pwm, "applied_pwm_RL": pwm, "applied_pwm_RR": pwm,
              "stop_reason": "ZERO_CMD"}
    return NS(header=header(), status=[NS(name="dynamuhsim_base", hardware_id="esp32-s3",
        values=[NS(key=k, value=val) for k, val in values.items()])])


@pytest.fixture
def cache():
    clock = Clock()
    cache = TelemetryCache(clock=clock, wall=lambda: 1700000000.)
    cache.ros_ok = True
    cache.receive("diagnostics", diagnostic())
    cache.receive("imu", NS(header=header(), orientation_covariance=[-1.]+[0.]*8,
        linear_acceleration=v(0., 0., 9.81), angular_velocity=v(.1, .2, .3)))
    cache.receive("encoders", NS(header=header(), name=JOINTS, velocity=[2*math.pi]*4, position=[1.]*4))
    return cache, clock


def test_real_sensor_mapping_units_no_fabrication(cache):
    cache, _ = cache
    snap = cache.snapshot()
    assert snap.status.hardwareConnected and snap.status.rosConnected
    assert snap.status.controlVerified is False
    assert snap.status.battery is None and snap.status.moving is None
    t = snap.telemetry
    assert t.imu.orientation is None and t.imu.angular == (.1, .2, .3)
    assert t.imu.acceleration == (0., 0., 9.81)
    assert t.wheels[0].rpm == pytest.approx(60.)
    assert t.wheels[0].velocity == pytest.approx(2*math.pi*.031)
    assert t.commanded is None and t.pose is None and t.lidar is None and t.tracks == []


def test_stale_imu_independent_of_device_status(cache):
    cache, clock = cache
    clock.value += .6
    snap = cache.snapshot()
    assert snap.status.hardwareConnected
    assert snap.telemetry.imu is None and snap.telemetry.wheels == []
    assert not snap.sensors["imu"].valid and snap.sensors["imu"].ageMs == pytest.approx(600)
    assert snap.sensors["imu"].updatedAt is not None
    clock.value += 3
    assert not cache.snapshot().status.hardwareConnected


def test_esp32_encoder_unavailable(cache):
    cache, _ = cache
    cache.receive("diagnostics", diagnostic(agent="false", encoder="UNCALIBRATED"))
    snap = cache.snapshot()
    assert not snap.status.hardwareConnected and snap.status.rosConnected
    assert snap.telemetry.wheels == []
    assert not snap.sensors["encoders"].valid


def test_invalid_sample_recovers_without_refreshing_stale_data(cache):
    cache, _ = cache
    msg = NS(header=header(), orientation_covariance=[-1.]+[0.]*8,
             linear_acceleration=v(float("nan")), angular_velocity=v())
    cache.receive("imu", msg)
    assert cache.snapshot().telemetry.imu is None
    msg.linear_acceleration = v(1, 2, 3)
    cache.receive("imu", msg)
    assert cache.snapshot().telemetry.imu.acceleration == (1, 2, 3)
    msg.header.stamp = NS(sec=0, nanosec=0)
    cache.receive("imu", msg)
    assert not cache.snapshot().sensors["imu"].valid


def test_lidar_invalid_returns_are_null_not_zero(cache):
    cache, _ = cache
    cache.receive("lidar", NS(header=header("laser_frame"), ranges=[1., math.inf, math.nan, .01], range_min=.1,
        range_max=12., scan_time=.1, angle_min=-1., angle_increment=.5))
    scan = cache.snapshot().telemetry.lidar
    assert scan.ranges == [1., None, None, None]
    assert scan.nearest == 1. and scan.rate == 10.


def test_map_bounds_and_odom_frame_separation(cache):
    cache, _ = cache
    origin = NS(position=v(1, 2), orientation=NS(x=0., y=0., z=0., w=1.))
    cache.receive("map", NS(header=header("map"), info=NS(width=2, height=2, resolution=.05, origin=origin), data=[-1, 0, 100, 50]))
    assert cache.snapshot().telemetry.map.cells == [-1, 0, 100, 50]
    cache.receive("odom", NS(header=header("odom"), pose=NS(pose=origin), twist=NS(twist=NS(linear=v(.2), angular=v(z=.3)))))
    snap = cache.snapshot()
    assert snap.telemetry.pose is None
    assert snap.telemetry.odomPose.x == 1 and snap.telemetry.velocity.vx == .2
    assert not snap.telemetry.navigation.localized
    assert not snap.telemetry.navigation.goalSubmissionEnabled


def test_provider_offline_backoff_reconnect_and_cache_expiry(cache):
    cache, clock = cache
    provider = JetsonRosProvider(Settings(robot_provider="jetson_ros"), clock=clock)
    def fail(path):
        raise ConnectionError("secret-must-not-escape")
    provider.request = fail
    provider.poll()
    assert provider.snapshot().source == "unavailable"
    assert "secret" not in provider.snapshot().bridge.error
    assert provider.backoff == 1.
    clock.value += 1
    # Bridge clock uses a real UTC envelope for this provider contract.
    data = cache.snapshot().model_dump(mode="json")
    from datetime import datetime, timezone
    data["timestamp"] = datetime.now(timezone.utc).isoformat()
    provider.request = lambda path: data
    provider.poll()
    assert provider.snapshot().source == "live"
    assert not provider.snapshot().status.controlVerified
    clock.value += 3
    assert provider.snapshot().source == "unavailable"
    assert provider.snapshot().telemetry is None


def test_bridge_auth_locked_control_and_truthful_stop(cache):
    cache, _ = cache
    client = TestClient(bridge_app(cache=cache, token="a"*32))
    assert client.get("/health").status_code == 401
    headers = {"Authorization": "Bearer "+"a"*32}
    assert client.get("/snapshot", headers=headers).json()["source"] == "live"
    assert client.post("/control/claim", headers=headers, json={"source":"manual"}).status_code == 423
    stop = client.post("/control/stop", headers=headers).json()
    assert stop["requested"] and not stop["acknowledged"]
    with pytest.raises(ValueError):
        bridge_app(token="short")


def test_backend_websocket_mock_and_reconnect_without_ownership(cache, tmp_path):
    cache, _ = cache
    app = create_app(Settings(robot_provider="jetson_ros", settings_file=tmp_path/"settings.json"))
    frame = cache.snapshot()
    app.state.robot.snapshot = lambda: frame
    from app.api.auth import require_user, CurrentUser
    from app.db.models import Role
    from uuid import UUID
    app.dependency_overrides[require_user] = lambda: CurrentUser(id=UUID(int=1), email="admin@example.com", full_name="Unit Admin", role=Role.ADMIN)
    client = TestClient(app, headers={"Origin": "http://localhost:8080"})
    for _ in range(2):
        with client.websocket_connect("/ws/telemetry") as ws:
            snap = ws.receive_json()
            assert snap["source"] == "live"
            assert snap["status"]["ownership"] is None
            ws.send_text('{"command":"move","vx":1}')
            assert ws.receive_json()["telemetry"]["commanded"] is None
    assert client.post("/api/control/claim", json={"source": "manual"}).status_code == 401
    assert client.post("/api/navigation/goal", json={"x": 1}).status_code == 423
    assert client.put("/api/settings", json={}).status_code == 423
    assert client.get("/api/navigation/status").json()["goalSubmissionEnabled"] is False


def test_proposed_launch_never_starts_competing_publisher():
    root = Path(__file__).resolve().parents[2]
    for name in ("ros_node.py", "service.py", "readonly.launch.py"):
        source = (root/"pbl6-web-bridge/jetson_bridge"/name).read_text()
        tree = ast.parse(source)
        assert not any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "create_publisher" for n in ast.walk(tree))
    launch = (root/"pbl6-web-bridge/jetson_bridge/readonly.launch.py").read_text()
    assert "navigation.launch.py" not in launch and "cmd_vel_bridge_node.py" not in launch


def test_deployment_shared_files_match_pc_backend():
    root = Path(__file__).resolve().parents[2]
    for name in ('requirements.txt', 'app/schemas/robot.py'):
        assert (root/'backend'/name).read_bytes() == (root/'pbl6-web-bridge/backend'/name).read_bytes()
    assert not list((root/'jetson_bridge').glob('*.py'))  # Private local .env and bytecode are allowed.


def test_stale_diagnostics_does_not_hide_independently_fresh_encoders(cache):
    state, clock = cache
    clock.value += 3.1
    state.graph_at = clock()
    frame = header()
    frame.stamp.nanosec = 0
    frame.stamp.sec += 3
    state.wall = lambda: 1700000003.1
    state.receive("encoders", NS(header=frame, name=JOINTS, velocity=[0.] * 4, position=[1.] * 4))
    snap = state.snapshot()
    assert snap.sensors["diagnostics"].state == "STALE"
    assert snap.sensors["encoders"].state == "LIVE"
    assert len(snap.telemetry.wheels) == 4


def test_bridge_negotiates_compact_snapshot(cache):
    state, _ = cache
    origin = NS(position=v(), orientation=NS(x=0., y=0., z=0., w=1.))
    state.receive("map", NS(header=header("map"), info=NS(width=200, height=200, resolution=.05, origin=origin),
                            data=[-1] * 40000))
    client = TestClient(bridge_app(cache=state, token="b" * 32))
    headers = {"Authorization": "Bearer " + "b" * 32}
    plain = client.get("/snapshot", headers={**headers, "Accept-Encoding": "identity"})
    packed = client.get("/snapshot", headers={**headers, "Accept-Encoding": "gzip"})
    assert plain.headers.get("content-encoding") is None
    assert packed.headers["content-encoding"] == "gzip"
    assert int(packed.headers["content-length"]) < len(plain.content) / 4
    assert packed.json() == plain.json()


def test_provider_accepts_bounded_gzip_snapshot(monkeypatch):
    from gzip import compress
    from io import BytesIO
    from urllib.request import Request

    provider = JetsonRosProvider(Settings(robot_provider="jetson_ros",
        jetson_bridge_url="http://127.0.0.1:8765", jetson_bridge_token="b" * 32))
    payload = b'{"source":"live"}'

    def upstream(raw):
        def open_snapshot(request: Request, timeout):
            assert request.get_header("Accept-encoding") == "gzip"
            response = BytesIO(compress(raw))
            response.headers = {"Content-Encoding": "gzip"}
            return response
        return open_snapshot

    monkeypatch.setattr(provider.opener, "open", upstream(payload))
    assert provider.request("/snapshot") == {"source": "live"}
    monkeypatch.setattr(provider.opener, "open", upstream(b" " * 3_000_001))
    with pytest.raises(ValueError, match="size limit"):
        provider.request("/snapshot")
