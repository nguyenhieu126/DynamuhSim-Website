import math

import pytest

from jetson_bridge.thingsboard.rpc_handler import RpcHandler
from jetson_bridge.thingsboard.simulator import Simulator


class Clock:
    def __init__(self):
        self.now = 100.

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


@pytest.fixture
def rig():
    clock = Clock()
    simulator = Simulator(clock=clock, wall=clock)
    handler = RpcHandler(simulator, wall=clock, clock=clock)

    def call(method, params=None, request_id=None):
        if request_id is None:
            call.counter += 1
            request_id = str(call.counter)
        return handler.handle(request_id, {"method": method, "params": params or {}})

    call.counter = 0
    return clock, simulator, handler, call


@pytest.mark.parametrize(
    "direction,velocity,signs",
    [
        ("forward", (.3, 0., 0.), (1, 1, 1, 1)),
        ("backward", (-.3, 0., 0.), (-1, -1, -1, -1)),
        ("strafe_left", (0., .3, 0.), (-1, 1, 1, -1)),
        ("strafe_right", (0., -.3, 0.), (1, -1, -1, 1)),
        ("rotate_left", (0., 0., .6), (-1, 1, -1, 1)),
        ("rotate_right", (0., 0., -.6), (1, -1, 1, -1)),
    ],
)
def test_movement_updates_velocity_wheels_and_pose_consistently(rig, direction, velocity, signs):
    clock, simulator, _, call = rig
    assert call("moveRobot", {"direction": direction, "issuedAtMs": 100000, "expiresAtMs": 101000})["accepted"]
    clock.advance(.5)
    t = simulator.snapshot().telemetry
    assert (t.velocity.vx, t.velocity.vy, t.velocity.wz) == pytest.approx(velocity)
    assert tuple(math.copysign(1, w.rpm) for w in t.wheels) == signs
    assert t.odomPose.x == pytest.approx(velocity[0] * .5)
    assert t.odomPose.y == pytest.approx(velocity[1] * .5)
    assert t.imu.orientation[2] == pytest.approx(math.degrees(velocity[2] * .5))
    assert t.odomPose.yaw == pytest.approx(t.imu.orientation[2])


def test_target_speed_slider_does_not_start_or_resume(rig):
    _, simulator, _, call = rig
    assert call("setTargetSpeed", {"speed": .75})["target_linear_speed"] == .75
    assert simulator.snapshot().telemetry.velocity.vx == 0
    assert call("moveRobot", {"direction": "forward", "issuedAtMs": 100000, "expiresAtMs": 101000})["accepted"]
    assert simulator.snapshot().telemetry.velocity.vx == .75
    assert call("stopRobot")["accepted"]
    assert call("setTargetSpeed", {"speed": .5})["accepted"]
    t = simulator.snapshot().telemetry
    assert t.velocity.vx == 0
    assert all(w.rpm == 0 for w in t.wheels)


@pytest.mark.parametrize(
    "method,params",
    [
        ("unknown", {}),
        ("setTargetSpeed", {"speed": 1.1}),
        ("setTargetSpeed", {"speed": True}),
        ("setTargetSpeed", {"speed": float("nan")}),
        ("setTargetSpeed", {"speed": float("inf")}),
        ("setTargetSpeed", {"speed": 10 ** 1000}),
        ("setAngularSpeed", {"speed": -1}),
        ("moveRobot", {"direction": "diagonal", "issuedAtMs": 100000, "expiresAtMs": 101000}),
        ("moveRobot", {"direction": "forward"}),
        ("moveRobot", {"direction": "forward", "issuedAtMs": 99000, "expiresAtMs": 99999}),
        ("moveRobot", {"direction": "forward", "issuedAtMs": 100000, "expiresAtMs": 120000}),
        ("setControlMode", {"mode": "bad"}),
    ],
)
def test_invalid_rpc_cannot_start_motion(rig, method, params):
    _, simulator, _, call = rig
    assert not call(method, params)["accepted"]
    assert simulator.snapshot().telemetry.velocity.vx == 0


def test_mode_change_stops_movement_and_manual_is_required(rig):
    _, simulator, _, call = rig
    assert call("moveRobot", {"direction": "forward", "issuedAtMs": 100000, "expiresAtMs": 101000})["accepted"]
    assert call("setControlMode", {"mode": "auto"})["control_mode"] == "auto"
    assert simulator.snapshot().telemetry.velocity.vx == 0
    assert not call("moveRobot", {"direction": "forward", "issuedAtMs": 100000, "expiresAtMs": 101000})["accepted"]
    assert call("setControlMode", {"mode": "manual"})["accepted"]
    assert simulator.snapshot().telemetry.velocity.vx == 0


def test_duplicate_does_not_renew_lease_and_timeout_integrates_only_valid_motion(rig):
    clock, simulator, _, call = rig
    assert call("moveRobot", {"direction": "forward", "issuedAtMs": 100000, "expiresAtMs": 101000}, "1")["accepted"]
    clock.advance(.5)
    assert not call("moveRobot", {"direction": "forward", "issuedAtMs": 100500, "expiresAtMs": 101500}, "1")["accepted"]
    clock.advance(1.5)
    t = simulator.snapshot().telemetry
    assert t.odomPose.x == pytest.approx(.3)
    assert t.velocity.vx == 0
    assert all(w.rpm == 0 for w in t.wheels)


def test_disconnect_stops_and_no_replay_after_reconnect(rig):
    clock, simulator, handler, call = rig
    params = {"direction": "forward", "issuedAtMs": 100000, "expiresAtMs": 101000}
    assert call("moveRobot", params, "1")["accepted"]
    clock.advance(.25)
    handler.disconnect()
    assert not call("moveRobot", params, "1")["accepted"]
    clock.advance(.25)
    t = simulator.snapshot().telemetry
    assert t.velocity.vx == 0
    assert t.odomPose.x == pytest.approx(.075)
    assert not call("moveRobot", params, "2")["accepted"]
    assert call("moveRobot", {**params, "issuedAtMs": 100500}, "3")["accepted"]


def test_live_rpc_is_locked():
    handler = RpcHandler()
    assert not handler.handle("1", {"method": "stopRobot", "params": {}})["accepted"]
    state = handler.handle("2", {"method": "getControlState", "params": {}})
    assert state["accepted"]
    assert state["control_enabled"] is False


def test_demo_snapshot_and_metrics_are_explicitly_simulated(rig):
    _, simulator, _, _ = rig
    snap = simulator.snapshot()
    assert snap.source == "demo"
    assert snap.sensors["imu"].valid
    assert snap.telemetry.camera.rgb
    assert snap.telemetry.lidar.nearest > 0
    assert set(simulator.system_metrics()) == {"jetson_cpu", "jetson_ram", "jetson_temperature"}


def test_disabled_demo_rejects_mutations(rig):
    clock, simulator, _, _ = rig
    handler = RpcHandler(simulator, enabled=False, wall=clock, clock=clock)
    assert not handler.handle("1", {"method": "moveRobot",
        "params": {"direction": "forward", "issuedAtMs": 100000, "expiresAtMs": 101000}})["accepted"]
    assert simulator.snapshot().telemetry.velocity.vx == 0


def test_delayed_move_before_connect_or_stop_is_rejected(rig):
    clock, simulator, handler, call = rig
    params = {"direction": "forward", "issuedAtMs": 100000, "expiresAtMs": 101000}
    clock.advance(.05)
    handler.connect()
    assert not call("moveRobot", params)["accepted"]
    clock.advance(.05)
    assert call("moveRobot", {**params, "issuedAtMs": 100100})["accepted"]
    clock.advance(.05)
    assert call("stopRobot")["accepted"]
    assert not call("moveRobot", {**params, "issuedAtMs": 100100})["accepted"]
    assert simulator.snapshot().telemetry.velocity.vx == 0


def test_move_rejects_future_issue_time_or_excessive_validity(rig):
    _, _, _, call = rig
    assert not call("moveRobot", {"direction": "forward", "issuedAtMs": 100001,
        "expiresAtMs": 101000})["accepted"]
    assert not call("moveRobot", {"direction": "forward", "issuedAtMs": 98000,
        "expiresAtMs": 101000})["accepted"]


def test_out_of_order_move_cannot_override_newer_direction(rig):
    clock, simulator, _, call = rig
    clock.advance(.1)
    assert call("moveRobot", {"direction": "forward", "issuedAtMs": 100100,
        "expiresAtMs": 101000})["accepted"]
    assert not call("moveRobot", {"direction": "backward", "issuedAtMs": 100000,
        "expiresAtMs": 101000})["accepted"]
    assert simulator.snapshot().telemetry.velocity.vx == .3


def test_mode_change_invalidates_pending_move_even_after_return_to_manual(rig):
    clock, simulator, _, call = rig
    clock.advance(.1)
    assert call("setControlMode", {"mode": "auto"})["accepted"]
    clock.advance(.1)
    assert call("setControlMode", {"mode": "manual"})["accepted"]
    assert not call("moveRobot", {"direction": "forward", "issuedAtMs": 100000,
        "expiresAtMs": 101000})["accepted"]
    assert simulator.snapshot().telemetry.velocity.vx == 0


def test_backward_wall_clock_does_not_lower_stop_cutoff():
    steady, wall = Clock(), Clock()
    simulator = Simulator(clock=steady, wall=wall)
    handler = RpcHandler(simulator, wall=wall, clock=steady)
    wall.advance(.5)
    handler.disconnect()
    wall.advance(-.25)
    handler.connect()
    wall.advance(.1)
    payload = {"method": "moveRobot", "params": {
        "direction": "forward", "issuedAtMs": 100300, "expiresAtMs": 101000,
    }}
    assert not handler.handle("delayed", payload)["accepted"]
    assert simulator.snapshot().telemetry.velocity.vx == 0
