"""Regression tests for control that used to end by itself: clocks, leases, tabs, links and database."""
import threading
import time
from io import BytesIO
from types import SimpleNamespace as NS
from urllib.error import HTTPError
from uuid import uuid4

import pytest
from fastapi import HTTPException, WebSocketException
from fastapi.testclient import TestClient
from starlette.requests import HTTPConnection
from starlette.websockets import WebSocketDisconnect

from app.api.auth import CurrentUser, require_user
from app.api.control import Heartbeat, Command
from app.core.config import Settings
from app.db.models import Role
from app.main import create_app
from app.schemas.robot import Navigation, Telemetry
from app.services.control import OperatorControl, PRIOR_GOAL
from app.websocket import telemetry
from dynamuhsim_control.arbiter import Arbiter
from jetson_bridge.navigation import NavigationAdapter
from jetson_bridge.runtime import ControlRuntime
from jetson_bridge.telemetry import TelemetryCache
from test_control_api import Bridge, auth, client  # noqa: F401  (fixture)


class Clock:
    def __init__(self, value=100.):
        self.value = value

    def __call__(self):
        return self.value


class NavBridge(Bridge):
    def snapshot(self):
        snap = super().snapshot()
        snap.telemetry = Telemetry(navigation=Navigation(acquireEnabled=True, goalSubmissionEnabled=True))
        return snap


def control(bridge, clock, **settings):
    settings = {"control_lease_ms": 1000, "auto_lease_ms": 3000, "enable_navigation": True, **settings}
    return OperatorControl(Settings(robot_provider="jetson_ros", enable_live_control=True, **settings),
                           bridge, clock=clock, wall=clock)


@pytest.mark.parametrize("source", ["manual", "autonomous"])
def test_backend_lease_longer_than_the_jetson_allows_does_not_end_control(monkeypatch, source):
    """Two .env files disagreed: every frame was refused with HTTP 422 and the next with 423."""
    monkeypatch.setenv("PBL6_MAX_LEASE_MS", "200")
    monkeypatch.delenv("PBL6_AUTO_LEASE_MS", raising=False)
    clock = Clock()
    policy = Arbiter(enabled=True, timeout=1., clock=clock)
    policy.connectivity(True)
    cache = TelemetryCache()
    runtime = ControlRuntime(cache)
    runtime.node = NS(policy=policy)
    monkeypatch.setattr(cache, "snapshot", lambda: NS(telemetry=NS(navigation=NS(acquireEnabled=True))))

    class Link(NavBridge):
        def request(self, path, method="GET", body=None):
            return runtime.claim(body["source"]) if path == "/control/claim" else runtime.command(NS(**body), heartbeat=True)

    c = control(Link(), clock)
    reply = c.claim("operator", source, parallel_frames=True)
    assert reply["validForMs"] == 200
    for sequence in range(1, 6):
        clock.value += .1
        assert c.command("operator", Heartbeat(sequence=sequence, issuedAtMs=clock() * 1000 - 5, controlId=reply["controlId"]),
                         heartbeat=True)["accepted"]
    assert policy.lease and c.lease


def test_browser_clock_drift_does_not_end_a_long_session_or_extend_the_lease():
    clock, bridge = Clock(), Bridge()
    c = control(bridge, clock)
    c.claim("operator", "manual")
    c.command("operator", Heartbeat(sequence=1, issuedAtMs=clock() * 1000 + 40), heartbeat=True)
    assert bridge.calls[-1][1]["expiresAtMs"] == clock() * 1000 + 1000
    assert c.deadline == pytest.approx(clock() + 1)
    with pytest.raises(HTTPException) as error:
        c.command("operator", Heartbeat(sequence=2, issuedAtMs=clock() * 1000 + 5000), heartbeat=True)
    assert error.value.status_code == 422


class FlakyBridge(Bridge):
    failure = None

    def request(self, path, method="GET", body=None):
        if self.failure and path != "/control/claim":
            self.calls.append((path, body))
            raise self.failure
        return super().request(path, method, body)


def test_one_lost_frame_keeps_control_but_a_silent_link_stops():
    clock, bridge = Clock(), FlakyBridge()
    c = control(bridge, clock)
    c.claim("operator", "manual")
    move = lambda n: c.command("operator", Command(sequence=n, issuedAtMs=clock() * 1000, vx=.1, vy=0., wz=0.))
    assert move(1)["accepted"]
    bridge.failure = TimeoutError()
    clock.value += .5
    assert move(2) == {"accepted": False, "superseded": True, "transient": True}
    assert c.lease and "/control/stop" not in [path for path, _ in bridge.calls]
    clock.value += .6  # More than one lease without any confirmation from the Jetson.
    with pytest.raises(TimeoutError):
        move(3)
    assert c.lease is None and bridge.calls[-1][0] == "/control/stop"


@pytest.mark.parametrize("failure", [
    HTTPError("x", 423, "Locked", {}, BytesIO(b'{"detail":"Control dead-man expired"}')),
    HTTPError("x", 422, "Invalid", {}, BytesIO(b"{}")),
])
def test_jetson_rejection_is_never_treated_as_transient(failure):
    clock, bridge = Clock(), FlakyBridge()
    c = control(bridge, clock)
    c.claim("operator", "manual")
    bridge.failure = failure
    with pytest.raises(HTTPError):
        c.command("operator", Heartbeat(sequence=1, issuedAtMs=clock() * 1000), heartbeat=True)
    assert c.lease is None and bridge.calls[-1][0] == "/control/stop"


def test_undelivered_zero_velocity_always_escalates_to_stop():
    clock, bridge = Clock(), FlakyBridge()
    c = control(bridge, clock)
    c.claim("operator", "manual")
    bridge.failure = TimeoutError()
    with pytest.raises(TimeoutError):
        c.command("operator", Command(sequence=1, issuedAtMs=clock() * 1000, vx=0., vy=0., wz=0.))
    assert c.lease is None and bridge.calls[-1][0] == "/control/stop"


def test_claim_waits_for_the_previous_goal_to_finish_cancelling(monkeypatch):
    """Switching Auto -> Manual during a run answered HTTP 423 until Nav2 confirmed the cancel."""
    class Busy(Bridge):
        refusals = 2

        def request(self, path, method="GET", body=None):
            if path == "/control/claim" and self.refusals:
                self.refusals -= 1
                raise HTTPError(path, 423, "Locked", {}, BytesIO(f'{{"detail":"{PRIOR_GOAL}"}}'.encode()))
            return super().request(path, method, body)

    bridge = Busy()
    assert control(bridge, time.monotonic).claim("operator", "manual")["acquired"]
    assert bridge.refusals == 0


def test_two_tabs_share_one_session_and_a_late_release_cannot_end_the_new_run(client):  # noqa: F811
    browser, bridge = client
    first = auth(browser)
    second = auth(browser)  # Another tab, same cookies.
    assert first == second
    original = bridge.request
    bridge.request = lambda path, method="GET", body=None: {
        **original(path, method, body), "orderedFrames": True, "jetsonMonotonicMs": 1.}
    claim = {"source": "manual", "parallelFrames": True}
    old = browser.post("/api/control/claim", headers=first, json=claim).json()["controlId"]
    new = browser.post("/api/control/claim", headers=second, json=claim).json()["controlId"]
    assert browser.post("/api/control/release", headers=first, json={"controlId": old}).json() == {"released": True}
    owner = browser.app.state.control
    assert owner.control_id == new and owner.lease
    assert browser.post("/api/control/release", headers=second, json={"controlId": new}).status_code == 200
    assert owner.lease is None


def test_goal_can_be_cancelled_while_sensors_and_localization_are_down():
    clock, bridge = Clock(), NavBridge()
    c = control(bridge, clock)
    c.claim("operator", "autonomous")
    bridge.snapshot = lambda: pytest.fail("Cancelling must not depend on readiness")
    assert c.cancel("operator")["requested"]
    assert c.lease is None and bridge.calls[-1][0] == "/control/stop"


def test_goal_waits_for_telemetry_to_show_the_fresh_claim():
    bridge = NavBridge()
    c = control(bridge, time.monotonic)
    c.claim("operator", "autonomous")
    ready, original = threading.Event(), bridge.snapshot

    def lagging():
        snap = original()
        snap.telemetry.navigation.goalSubmissionEnabled = ready.is_set()
        return snap
    bridge.snapshot = lagging
    threading.Timer(.25, ready.set).start()
    goal = NS(model_dump=lambda: {"x": 1., "y": 2., "yaw": 0.})
    c.goal("operator", goal)
    assert bridge.calls[-1][0] == "/navigation/goal"


def test_crashed_nav2_does_not_block_manual_control_forever():
    policy = Arbiter(enabled=True, timeout=1.)
    policy.connectivity(True)
    adapter = NavigationAdapter(None, NS(navigation_result=None), policy, enabled=True)
    runtime = ControlRuntime(TelemetryCache())
    runtime.node, runtime.navigation = NS(policy=policy), adapter
    adapter.handle = NS(cancel_goal_async=lambda: NS(add_done_callback=lambda callback: None))
    policy.stop("Control dead-man expired")
    adapter.cancel()
    assert policy.reason == "Control dead-man expired"  # The first cause stays visible.
    with pytest.raises(PermissionError, match=PRIOR_GOAL):
        runtime.claim("manual")
    adapter.cancel_at -= 6
    assert runtime.claim("manual")["lease"]
    assert policy.autonomous((.1, 0., 0.)) is False  # The forgotten goal has no authority to move.


def test_database_outage_does_not_close_telemetry_but_a_sign_out_does(tmp_path, monkeypatch):
    app = create_app(Settings(_env_file=None, settings_file=tmp_path / "s.json"))

    def signed_in(connection: HTTPConnection):
        return CurrentUser(id=uuid4(), email="viewer@example.com", full_name="Viewer", role=Role.VIEWER)
    app.dependency_overrides[require_user] = signed_in
    answers = {"code": 1013, "calls": 0}

    def recheck(connection):
        answers["calls"] += 1
        raise WebSocketException(code=answers["code"])
    monkeypatch.setattr(telemetry, "SESSION_RECHECK_SECONDS", .02)
    monkeypatch.setattr(telemetry, "require_user", recheck)
    monkeypatch.setattr(app.state.network, "ws_period", lambda: .02)
    with TestClient(app).websocket_connect("/ws/telemetry", headers={"origin": "http://localhost:8080"}) as ws:
        for _ in range(12):
            ws.receive_json()
        assert answers["calls"] >= 2
        answers["code"] = 1008
        with pytest.raises(WebSocketDisconnect) as closed:
            for _ in range(200):
                ws.receive_json()
        assert closed.value.code == 1008
