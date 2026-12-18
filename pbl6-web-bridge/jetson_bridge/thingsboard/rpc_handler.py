"""ThingsBoard RPC validation, replay protection and DEMO-only control."""
import time
from threading import RLock


DIRECTIONS = {
    "forward": (1, 0, 0),
    "backward": (-1, 0, 0),
    "strafe_left": (0, 1, 0),
    "strafe_right": (0, -1, 0),
    "rotate_left": (0, 0, 1),
    "rotate_right": (0, 0, -1),
}
MAX_COMMAND_AGE_MS = 2000
COMMAND_LEASE_SEC = 1.0
REPLAY_WINDOW_SEC = 5.0
MAX_RECENT_REQUESTS = 512


def numeric(value, minimum, maximum):
    return (
        type(value) in (float, int)
        and minimum <= value <= maximum
    )


class RpcHandler:
    def __init__(self, simulator=None, enabled=True, wall=time.time, clock=time.monotonic):
        self.simulator = simulator
        self.enabled = enabled
        self.wall = wall
        self.clock = clock
        self.lock = RLock()
        self.recent = {}
        self.movement_cutoff_ms = -float("inf")

    def control_state(self):
        if self.simulator is None:
            return {
                "control_enabled": False,
                "command_status": "live_control_locked",
            }
        state = self.simulator.control_state()
        state["control_enabled"] = self.enabled and state["control_enabled"]
        return state

    def handle(self, request_id, payload):
        with self.lock:
            try:
                self._dispatch(request_id, payload)
            except (ValueError, PermissionError) as error:
                return {"accepted": False, "error": str(error), **self.control_state()}
            return {"accepted": True, **self.control_state()}

    def _dispatch(self, request_id, payload):
        if not isinstance(request_id, str) or not 0 < len(request_id) <= 128:
            raise ValueError("Invalid request ID")
        if not isinstance(payload, dict) or set(payload) - {"method", "params"}:
            raise ValueError("Invalid RPC payload")
        method, params = payload.get("method"), payload.get("params", {})
        if not isinstance(method, str) or not isinstance(params, dict):
            raise ValueError("Expected method string and params object")
        if method == "getControlState":
            if params:
                raise ValueError("getControlState accepts no params")
            return
        if not self.enabled or self.simulator is None:
            raise PermissionError("ThingsBoard control disabled")
        if method == "stopRobot" and not params:
            # STOP is idempotent and must work even under duplicate or overload.
            self.invalidate_movement("stopped")
            return
        now = self.clock()
        self.recent = {
            key: deadline for key, deadline in self.recent.items() if deadline > now
        }
        if request_id in self.recent:
            raise ValueError("Duplicate request")
        if len(self.recent) >= MAX_RECENT_REQUESTS:
            raise PermissionError("RPC rate limit exceeded")
        self.recent[request_id] = now + REPLAY_WINDOW_SEC
        if method in ("setTargetSpeed", "setAngularSpeed"):
            maximum = 1.0 if method == "setTargetSpeed" else 1.2
            if set(params) != {"speed"} or not numeric(params["speed"], 0, maximum):
                raise ValueError(f"Speed must be between 0 and {maximum}")
            self.simulator.set_speed(float(params["speed"]), angular=method == "setAngularSpeed")
        elif method == "setControlMode":
            if set(params) != {"mode"} or params["mode"] not in ("manual", "auto"):
                raise ValueError("Mode must be manual or auto")
            self.simulator.set_mode(params["mode"])
            self.movement_cutoff_ms = max(self.movement_cutoff_ms, self.wall() * 1000)
        elif method == "moveRobot":
            if set(params) != {"direction", "issuedAtMs", "expiresAtMs"}:
                raise ValueError("Movement requires direction, issuedAtMs and expiresAtMs")
            direction = params["direction"]
            if not isinstance(direction, str) or direction not in DIRECTIONS:
                raise ValueError("Invalid movement direction")
            wall_ms = self.wall() * 1000
            issued = params["issuedAtMs"]
            expiry = params["expiresAtMs"]
            if (not numeric(issued, wall_ms - MAX_COMMAND_AGE_MS, wall_ms)
                    or issued <= self.movement_cutoff_ms
                    or not numeric(expiry, wall_ms, issued + MAX_COMMAND_AGE_MS)
                    or expiry <= wall_ms):
                raise ValueError("Stale or future command deadline")
            lease = min(COMMAND_LEASE_SEC, (expiry - wall_ms) / 1000)
            self.simulator.move(direction, lease)
            self.movement_cutoff_ms = issued
        else:
            raise ValueError("Unknown RPC method or invalid params")

    def invalidate_movement(self, reason):
        with self.lock:
            self.movement_cutoff_ms = max(self.movement_cutoff_ms, self.wall() * 1000)
            if self.simulator is not None:
                self.simulator.stop(reason)

    def connect(self):
        self.invalidate_movement("connected_stopped")

    def disconnect(self):
        self.invalidate_movement("disconnected")
