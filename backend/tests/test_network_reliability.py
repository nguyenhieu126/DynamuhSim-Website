"""Network reliability: grid delta, degraded hold, idempotent retries, STOP isolation, camera on demand."""
import asyncio
import json
import struct
import threading
import time
from types import SimpleNamespace as NS
from urllib.error import HTTPError

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from backend.app.schemas.robot import Lidar, OccupancyGrid, Pose  # bridge-side DTOs
from app.services import network
from app.services.control import OperatorControl
from app.services.providers import JetsonRosProvider, LinkMetrics
from app.websocket.telemetry import encode_frame
from jetson_bridge import camera
from jetson_bridge.service import IdempotencyCache, create_app as bridge_app, parse_have, serialize_snapshot
from jetson_bridge.telemetry import TelemetryCache


class Clock:
    def __init__(self, value=100.):
        self.value = value

    def __call__(self):
        return self.value


def grid(fill=0, w=40, h=30):
    return OccupancyGrid(width=w, height=h, resolution=.05, origin=Pose(x=-1.25, y=2.5, yaw=0.), frame="map",
                         cells=[fill] * (w * h))


def live_cache(clock=None):
    cache = TelemetryCache(clock=clock or time.monotonic)
    cache.ros_ok = True
    cache.graph_at = cache.clock()
    now = time.time()
    st = NS(sec=int(now), nanosec=0)
    cache.store("diagnostics", {"agent_connected": "true", "encoder_available": "ready", "imu_initialized": "true"},
                None, False)
    cache.store("map", grid(0), st)
    cache.store("keepout", grid(100), None, False)
    cache.store("lidar", Lidar(ranges=[1.0, None, 2.0], min=.1, max=12.), st)
    for key in list(cache.samples):
        cache.discovery[key] = ""
    return cache


# --------------------------------------------------------------------------- bridge side
def test_legacy_snapshot_is_unchanged_and_delta_omits_held_grids():
    cache = live_cache()
    legacy = json.loads(serialize_snapshot(cache))
    assert "gridVersions" not in legacy
    assert len(legacy["telemetry"]["map"]["cells"]) == 1200
    assert "bootId" not in legacy["bridge"]

    full = json.loads(serialize_snapshot(cache, have={}, compact=True, meta=("b" * 32, 1)))
    versions = full["gridVersions"]
    assert set(versions) == {"map", "keepoutMap"} and full["telemetry"]["map"]["cells"]
    assert full["bridge"]["bootId"] == "b" * 32 and full["bridge"]["sequence"] == 1

    steady = serialize_snapshot(cache, have=versions, compact=True)
    data = json.loads(steady)
    assert "map" not in data["telemetry"] and "keepoutMap" not in data["telemetry"]
    assert data["gridVersions"] == versions
    assert data["telemetry"]["lidar"]["ranges"] == [1.0, None, 2.0]  # None kept inside lists
    assert len(steady) * 2 < len(serialize_snapshot(cache))  # tiny test grids; real maps: see bench_payload.py


def test_grid_version_tracks_content_not_object_identity():
    cache = live_cache()
    first = cache.snapshot().gridVersions["map"]
    cache.store("map", grid(0), NS(sec=int(time.time()), nanosec=0))
    assert cache.snapshot().gridVersions["map"] == first
    changed = grid(0)
    changed.cells[5] = 100
    cache.store("map", changed, NS(sec=int(time.time()), nanosec=0))
    assert cache.snapshot().gridVersions["map"] != first
    moved = grid(0)
    moved.origin = Pose(x=0., y=0., yaw=0.)
    cache.store("map", moved, NS(sec=int(time.time()), nanosec=0))
    assert cache.snapshot().gridVersions["map"] not in (first,)


def test_have_header_parsing_rejects_garbage():
    assert parse_have("map=abc123,keepoutMap=00ff,costmap=zz,evil=1,map2=ab") == {"map": "abc123", "keepoutMap": "00ff"}
    assert parse_have("none") == {}


def test_lidar_and_path_rounded_to_millimetres_only():
    cache = live_cache()
    cache.receive("lidar", NS(header=NS(stamp=NS(sec=int(time.time()), nanosec=0), frame_id="laser"),
                              ranges=[1.23456789, float("inf")], range_min=.1, range_max=12., scan_time=.1,
                              angle_min=-1., angle_increment=.5))
    assert cache.snapshot().telemetry.lidar.ranges == [1.235, None]


def test_idempotent_replay_runs_operation_once():
    calls = []
    cache = IdempotencyCache()
    assert cache.run("k1", lambda: calls.append(1) or {"accepted": True}) == {"accepted": True}
    assert cache.run("k1", lambda: calls.append(2) or {"accepted": "second"}) == {"accepted": True}
    assert calls == [1] and cache.replays == 1
    from fastapi import HTTPException

    def rejected():
        calls.append(3)
        raise HTTPException(423, "Invalid or expired ownership")
    for _ in range(2):
        with pytest.raises(HTTPException) as error:
            cache.run("k2", rejected)
        assert error.value.status_code == 423
    assert calls == [1, 3]


def test_bridge_dedupes_retried_heartbeat_and_goal():
    executed = []

    class Runtime:
        node = None
        navigation = NS(submit=lambda lease, x, y, yaw: executed.append(("goal", x)) or {"requested": True})

        def command(self, body, heartbeat=False):
            executed.append(("hb" if heartbeat else "cmd", body.sequence))
            return {"accepted": True}

        def stop(self):
            executed.append(("stop",))
            return {"requested": True}

        def sync(self):
            pass

    client = TestClient(bridge_app(cache=live_cache(), token="a" * 32, runtime=Runtime()))
    headers = {"Authorization": "Bearer " + "a" * 32, "X-Request-ID": "req-0000000001"}
    body = {"lease": "l" * 40, "sequence": 7, "expiresAtMonotonicMs": 1.0}
    first = client.post("/control/heartbeat", headers=headers, json=body)
    again = client.post("/control/heartbeat", headers=headers, json=body)
    assert first.status_code == again.status_code == 200 and first.json() == again.json()
    goal = {"lease": "l" * 40, "x": 1.0, "y": 2.0, "yaw": 0.0}
    gh = {**headers, "X-Request-ID": "goal-000000001"}
    assert client.post("/navigation/goal", headers=gh, json=goal).status_code == 200
    assert client.post("/navigation/goal", headers=gh, json=goal).status_code == 200
    assert executed == [("hb", 7), ("goal", 1.0)]
    # Without an id (old backend) every request executes, exactly as before.
    plain = {"Authorization": headers["Authorization"]}
    client.post("/control/heartbeat", headers=plain, json=body)
    client.post("/control/heartbeat", headers=plain, json=body)
    assert executed.count(("hb", 7)) == 3
    # STOP stays available and is never deduplicated.
    assert client.post("/control/stop", headers=headers).status_code == 200
    assert client.post("/control/stop", headers=headers).status_code == 200
    assert executed.count(("stop",)) == 2
    metrics = client.get("/metrics", headers=plain).json()
    assert metrics["idempotentReplays"] == 2 and metrics["routes"]["/control/heartbeat"]["requests"] == 4


def test_bridge_snapshot_endpoint_delta_contract():
    client = TestClient(bridge_app(cache=live_cache(), token="a" * 32))
    auth = {"Authorization": "Bearer " + "a" * 32}
    legacy = client.get("/snapshot", headers=auth).json()
    assert "gridVersions" not in legacy and legacy["telemetry"]["map"]
    first = client.get("/snapshot", headers={**auth, "X-PBL6-Grid-Have": "none"}).json()
    have = ",".join(f"{k}={v}" for k, v in first["gridVersions"].items())
    second = client.get("/snapshot", headers={**auth, "X-PBL6-Grid-Have": have}).json()
    assert "map" not in second["telemetry"] and second["bridge"]["sequence"] == first["bridge"]["sequence"] + 1
    assert second["bridge"]["bootId"] == first["bridge"]["bootId"]


# --------------------------------------------------------------------------- camera on demand
def test_camera_encodes_only_while_watched_and_keeps_health_live():
    cache = live_cache()
    encoded = []
    worker = camera.CameraFrames(cache, encoder=lambda msg, key: encoded.append(key) or b"\xff\xd8jpeg", fps=30)
    now = time.time()
    raw = b"\x00\x01\x00\x00" + struct.pack("<iI", int(now), 0) + b"\x00" * 64

    class Stop:
        def __init__(self):
            self.n = 0

        def is_set(self):
            return self.n >= 1

        def wait(self, delay):
            self.n += 1
    worker.stopped = Stop()
    worker.submit("rgb", raw)
    worker.run()
    assert encoded == [] and cache.is_fresh("rgb")  # health from the CDR header, no JPEG work
    assert worker.metrics()["idle_skipped"] == 1
    assert worker.read("rgb") is None  # first read only signals demand
    assert worker.pending.get("rgb") is raw  # newest parked frame queued immediately
    assert camera.peek_stamp(raw).sec == int(now)
    assert camera.peek_stamp(b"\x00\x05" + b"\x00" * 12) is None


def test_camera_profile_defaults_and_overrides():
    assert camera.preview_settings({})["fps"] == 6.0
    low = camera.preview_settings({"PBL6_NETWORK_PROFILE": "low_bandwidth"})
    assert (low["width"], low["height"], low["quality"], low["fps"]) == (320, 240, 55, 3.0)
    assert camera.preview_settings({"PBL6_NETWORK_PROFILE": "LOW_BANDWIDTH", "PBL6_CAMERA_FPS": "2"})["fps"] == 2.0
    with pytest.raises(ValueError):
        camera.preview_settings({"PBL6_CAMERA_JPEG_QUALITY": "5"})


# --------------------------------------------------------------------------- backend provider
def provider_with(responses, clock, **overrides):
    settings = Settings(_env_file=None, robot_provider="jetson_ros", jetson_bridge_token="t" * 32, **overrides)
    provider = JetsonRosProvider(settings, clock=clock)
    seen = []

    def request(path, method="GET", body=None, binary=False):
        seen.append(provider.grid_have_header())
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item
    provider.request = request
    return provider, seen


def bridge_frame(cache, have, seq):
    data = json.loads(serialize_snapshot(cache, have=have, compact=True, meta=("c" * 32, seq)))
    return data


def test_provider_reuses_grids_and_announces_versions():
    cache, clock = live_cache(), Clock()
    first = bridge_frame(cache, {}, 1)
    second = bridge_frame(cache, first["gridVersions"], 2)
    provider, seen = provider_with([first, second], clock)
    provider.poll()
    provider.poll()
    snap = provider.snapshot()
    assert snap.telemetry.map is not None and len(snap.telemetry.map.cells) == 1200
    assert snap.telemetry.keepoutMap.cells[0] == 100
    assert seen[0] == "none" and "map=" in seen[1]
    assert snap.bridge.link == "LIVE" and snap.bridge.sequence == 2
    summary = provider.metrics.summary()["counters"]
    assert summary["grid_full"] == 2 and summary["grid_reused"] == 2


def test_provider_grid_desync_drops_grid_instead_of_guessing():
    cache, clock = live_cache(), Clock()
    frame = bridge_frame(cache, {"map": "0"}, 1)
    frame["gridVersions"]["map"] = "deadbeef"
    frame["telemetry"].pop("map", None)
    provider, _ = provider_with([frame], clock)
    provider.poll()
    snap = provider.snapshot()
    assert snap.telemetry.map is None and "map" not in (snap.gridVersions or {})
    assert provider.metrics.summary()["counters"]["grid_desync"] == 1


def test_one_failed_poll_degrades_instead_of_offline_and_ages_stay_honest():
    cache, clock = live_cache(), Clock()
    provider, _ = provider_with([bridge_frame(cache, {}, 1), TimeoutError("timed out"), TimeoutError()], clock,
                                bridge_stale_after_s=3.)
    provider.poll()
    clock.value += .4
    provider.poll()  # one lost poll
    snap = provider.snapshot()
    assert snap.source == "live" and snap.bridge.link == "DEGRADED" and not snap.bridge.connected
    assert "TimeoutError" in snap.bridge.error and snap.bridge.lastContactAgeMs == pytest.approx(400.)
    assert provider.link_state() == "DEGRADED"
    lidar_age = snap.sensors["lidar"].ageMs
    clock.value += 1.0  # lidar TTL (1 s) exceeded while the link is down: data is withdrawn, not shown as live
    snap = provider.snapshot()
    assert snap.sensors["lidar"].ageMs > lidar_age and not snap.sensors["lidar"].valid
    assert snap.telemetry.lidar is None
    clock.value += 2.0
    assert provider.snapshot().source == "unavailable" and provider.link_state() == "OFFLINE"
    assert provider.snapshot().bridge.link == "OFFLINE"


def test_backoff_is_capped_and_recovery_is_counted():
    cache, clock = live_cache(), Clock()
    errors = [ConnectionResetError()] * 6
    provider, _ = provider_with(errors + [bridge_frame(cache, {}, 1)], clock, bridge_max_backoff_s=2.)
    for _ in range(6):
        clock.value = max(clock.value, provider.next_attempt)
        provider.poll()
        assert provider.next_attempt - clock.value <= 2. * 1.2 + 1e-9
    clock.value = provider.next_attempt
    provider.poll()
    counters = provider.metrics.summary()["counters"]
    assert counters["disconnects"] == 1 and counters["reconnects"] == 1 and counters["consecutive_failures"] == 0
    assert provider.backoff == .5


def test_snapshot_restamped_to_backend_clock_and_skew_reported():
    cache, clock = live_cache(), Clock()
    frame = bridge_frame(cache, {}, 1)
    from datetime import datetime, timezone
    frame["timestamp"] = datetime.fromtimestamp(time.time() + 2.0, timezone.utc).isoformat()
    skewed = dict(frame)
    skewed["timestamp"] = datetime.fromtimestamp(time.time() + 30, timezone.utc).isoformat()
    provider, _ = provider_with([frame, skewed], clock)
    provider.poll()
    snap = provider.snapshot()
    assert 1500 < snap.bridge.clockSkewMs < 2500 and snap.bridge.sourceTimestamp == frame["timestamp"]
    assert abs(datetime.fromisoformat(snap.timestamp).timestamp() - time.time()) < 1
    provider.next_attempt = 0
    provider.poll()
    assert "clock skew" in provider.error


def test_out_of_order_snapshot_rejected_and_bridge_restart_detected():
    cache, clock = live_cache(), Clock()
    a = bridge_frame(cache, {}, 5)
    old = bridge_frame(cache, {}, 4)
    restarted = json.loads(serialize_snapshot(cache, have={}, compact=True, meta=("d" * 32, 1)))
    provider, _ = provider_with([a, old, restarted], clock)
    provider.poll()
    provider.poll()
    assert provider.sequence == 5 and provider.metrics.summary()["counters"]["out_of_order"] == 1
    provider.next_attempt = 0
    provider.poll()
    assert provider.boot_id == "d" * 32 and provider.metrics.summary()["counters"]["bridge_restarts"] == 1


def test_snapshot_copy_shares_grids_but_isolates_mutation():
    cache, clock = live_cache(), Clock()
    provider, _ = provider_with([bridge_frame(cache, {}, 1)], clock)
    provider.poll()
    one, two = provider.snapshot(), provider.snapshot()
    assert one.telemetry.map is two.telemetry.map  # no per-frame deep copy of 65k cells
    one.telemetry.lidar.ranges.append(9.0)
    one.sensors["lidar"].reason = "mutated"
    assert two.telemetry.lidar.ranges == [1.0, None, 2.0] and two.sensors["lidar"].reason == "OK"


class FakeConn:
    script = []
    made = []

    def __init__(self, host, port, timeout=None):
        self.sock, self.timeout = None, timeout
        FakeConn.made.append(self)

    def request(self, method, target, body=None, headers=None):
        step = FakeConn.script.pop(0)
        self.last = (method, target, dict(headers or {}))
        if isinstance(step, Exception):
            raise step

    def getresponse(self):
        return NS(read=lambda n: b'{"ok":true}', headers={}, status=200, reason="OK")

    def close(self):
        pass


def transport(monkeypatch):
    from app.services import providers
    monkeypatch.setattr(providers, "HTTPConnection", FakeConn)
    FakeConn.made.clear()
    settings = Settings(_env_file=None, robot_provider="jetson_ros", jetson_bridge_token="t" * 32)
    return JetsonRosProvider(settings)


def test_post_retried_only_on_stale_pooled_socket_with_same_request_id(monkeypatch):
    from http.client import RemoteDisconnected
    provider = transport(monkeypatch)
    FakeConn.script = [None]  # warm the control pool
    provider.request("/control/heartbeat", method="POST", body={})
    FakeConn.script = [RemoteDisconnected("closed"), None]
    assert provider.request("/control/heartbeat", method="POST", body={}) == {"ok": True}
    retried, fresh = FakeConn.made[0], FakeConn.made[1]
    assert fresh.last[2]["X-Request-ID"] == retried.last[2]["X-Request-ID"]
    # Fresh connection failing: no blind replay.
    provider._pools.clear()
    FakeConn.script = [ConnectionResetError(), None]
    with pytest.raises(ConnectionResetError):
        provider.request("/navigation/goal", method="POST", body={})
    assert provider.metrics.summary()["counters"]["retries"] == 1


def test_stop_retries_then_reports_delivery(monkeypatch):
    clock = Clock()
    settings = Settings(_env_file=None, robot_provider="jetson_ros", jetson_bridge_token="t" * 32)
    provider = JetsonRosProvider(settings, clock=clock)
    attempts = []

    def request(path, method="GET", body=None):
        attempts.append(provider._local.timeout)
        if len(attempts) < 3:
            raise TimeoutError()
        return {"stopId": "s1"}
    provider.request = request
    monkeypatch.setattr(time, "sleep", lambda s: None)
    result = provider.stop()
    assert result["delivered"] and result["attempts"] == 3 and all(t and t >= .3 for t in attempts)
    attempts.clear()
    provider.request = lambda *a, **k: (_ for _ in ()).throw(HTTPError("u", 401, "x", {}, None))
    assert provider.stop()["delivered"] is False


# --------------------------------------------------------------------------- control / executors
class Gate:
    def __init__(self):
        self.calls = []
        self.release = threading.Event()

    def control_snapshot(self):
        from app.schemas.robot import ControlStatus, RobotStatus, Snapshot
        return Snapshot(source="live", timestamp="2026-01-01T00:00:00+00:00",
                        status=RobotStatus(state="STOPPED", robot="t", hardwareConnected=True),
                        control=ControlStatus(enabled=True, ready=True))

    snapshot = control_snapshot

    def request(self, path, method="GET", body=None):
        self.calls.append((path, body))
        if path == "/control/claim":
            return {"lease": "l" * 48}
        return {"accepted": True}

    def stop(self):
        self.calls.append(("/control/stop", None))
        return {"requested": True}


def test_congested_link_sheds_motion_frames_but_never_zero_command():
    settings = Settings(_env_file=None, robot_provider="jetson_ros", enable_live_control=True, max_inflight_control=2)
    bridge = Gate()
    control = OperatorControl(settings, bridge)
    control.claim("s", "manual")
    control.inflight = 2
    now = time.time() * 1000
    hb = NS(sequence=1, issuedAtMs=now, controlId=None)
    assert control.command("s", hb, True)["congested"] is True
    move = NS(sequence=2, issuedAtMs=now, controlId=None, vx=.1, vy=0., wz=0.)
    assert control.command("s", move)["congested"] is True
    zero = NS(sequence=3, issuedAtMs=now, controlId=None, vx=0., vy=0., wz=0.)
    assert control.command("s", zero) == {"accepted": True}
    assert control.inflight == 2 and control.congested == 2
    assert [c[0] for c in bridge.calls] == ["/control/claim", "/control/command"]


def test_stop_runs_while_control_pool_is_saturated():
    gate = threading.Event()
    started = threading.Barrier(network.CONTROL._max_workers + 1, timeout=5)

    def blocked():
        started.wait()
        gate.wait(5)

    async def scenario():
        jobs = [asyncio.ensure_future(network.run_in(network.CONTROL, blocked)) for _ in range(network.CONTROL._max_workers)]
        await asyncio.get_running_loop().run_in_executor(None, started.wait)
        t0 = time.perf_counter()
        assert await network.run_in(network.SAFETY, lambda: "stopped") == "stopped"
        elapsed = time.perf_counter() - t0
        gate.set()
        await asyncio.gather(*jobs)
        return elapsed
    assert asyncio.run(scenario()) < .5


def test_auto_profile_degrades_and_recovers_with_hysteresis():
    clock = Clock(0.)
    metrics = LinkMetrics(clock)
    settings = Settings(_env_file=None, network_profile="AUTO", bridge_poll_interval=.25)
    profile = network.NetworkProfile(settings, metrics, clock=clock)
    clock.value = 20
    assert profile.name() == "NORMAL" and profile.ws_period() == .5
    for _ in range(5):
        metrics.poll_failed(TimeoutError())
    assert profile.name() == "LOW_BANDWIDTH" and profile.poll_interval() == .5 and profile.camera_period() == .5
    for _ in range(40):
        metrics.poll_ok(.05, 1000)
    assert profile.name() == "LOW_BANDWIDTH"  # held for HOLD_S
    clock.value += 16
    assert profile.name() == "NORMAL"
    fixed = network.NetworkProfile(Settings(_env_file=None, network_profile="LOW_BANDWIDTH", telemetry_ws_hz=2))
    assert fixed.ws_period() == .5 and fixed.camera_period() == .5


# --------------------------------------------------------------------------- websocket frames
def test_ws_frames_send_each_grid_version_once_per_socket():
    cache, clock = live_cache(), Clock()
    provider, _ = provider_with([bridge_frame(cache, {}, 1)], clock)
    provider.poll()
    sent = {}
    first = json.loads(encode_frame(provider.snapshot(), sent))
    second = json.loads(encode_frame(provider.snapshot(), sent))
    assert first["telemetry"]["map"]["cells"] and second["telemetry"].get("map") is None
    assert second["gridVersions"]["map"] == first["gridVersions"]["map"]
    legacy = json.loads(encode_frame(provider.snapshot(), {}))
    assert legacy["telemetry"]["map"]["cells"]
    # A grid that goes stale disappears from gridVersions, so the browser drops its copy.
    clock.value += 0.1
    snap = provider.snapshot()
    snap.telemetry.map = None
    snap.gridVersions.pop("map")
    third = json.loads(encode_frame(snap, sent))
    assert "map" not in third["gridVersions"] and "map" not in sent
