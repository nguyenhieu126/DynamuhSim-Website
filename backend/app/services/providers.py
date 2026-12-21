"""Backend provider boundary. No ROS dependencies or hardware command publishers."""
import gzip
import json
from http.client import HTTPConnection, HTTPSConnection, RemoteDisconnected
from io import BytesIO
import time
from threading import Lock
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler
from urllib.parse import urlsplit

from app.schemas.robot import BridgeInfo, RobotEvent, RobotStatus, Snapshot

CONTROL_SENSORS = ("diagnostics", "imu", "encoders")
SENSOR_TTL_MS = {
    "diagnostics": 3000, "imu": 500, "encoders": 500, "lidar": 1000, "odom": 1000,
    "map": 86400000, "keepout": 86400000, "costmap": 5000, "social_paths": 2000, "fused_markers": 2000,
    "tf": 4000, "rgb": 3000, "depth": 3000, "navigation": 3000, "localization": 86400000,
    "slam_pose": 2000, "path": 2000, "feedback": 2000,
}


def age_sensor(key, health, elapsed_ms, sensor_ttls=None):
    if health.ageMs is not None:
        health.ageMs += elapsed_ms
    ttl_ms = (sensor_ttls or {}).get(key, SENSOR_TTL_MS.get(key, 1000))
    if health.valid and (health.ageMs is None or health.ageMs > ttl_ms):
        health.valid, health.reason, health.state = False, "Stale data", "STALE"



class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Do not forward the bridge credential to another host.


class DemoProvider:
    def __init__(self, factory):
        self.factory = factory

    def snapshot(self):
        return self.factory()


class JetsonRosProvider:
    def __init__(self, settings, clock=time.monotonic):
        self.settings, self.clock = settings, clock
        self.latest = None
        self.lock = Lock()
        self.received = 0.
        self.error = "Jetson bridge has not connected"
        self.next_attempt = 0.
        self.backoff = .5
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
        self._default_opener_open = self.opener.open
        self._pool_lock = Lock()
        self._pool = []
        self._control_pool = []

    def _keepalive_request(self, url, parsed, path, method, payload, headers):
        key = (parsed.scheme, parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
        target = parsed.path.rstrip("/") + path
        cls = HTTPSConnection if parsed.scheme == "https" else HTTPConnection
        is_control = path.startswith("/control/") or path.startswith("/navigation/")
        pool = self._control_pool if is_control else self._pool
        for attempt in range(2):
            with self._pool_lock:
                conn = next((c for k, c in pool if k == key), None)
                if conn is not None:
                    pool.remove((key, conn))
            if conn is None:
                conn = cls(key[1], key[2], timeout=self.settings.bridge_timeout)
            try:
                conn.request(method, target, body=payload, headers=headers)
                response = conn.getresponse()
                raw = response.read(3_000_001)
                res_headers = response.headers
                status, reason = response.status, response.reason
            except (RemoteDisconnected, BrokenPipeError, ConnectionResetError):
                conn.close()
                if attempt == 0:
                    continue
                raise
            except Exception:
                conn.close()
                raise
            if len(raw) <= 3_000_000 and str(res_headers.get("Connection", "")).lower() != "close":
                with self._pool_lock:
                    if len(pool) < 4:
                        pool.append((key, conn))
                    else:
                        conn.close()
            else:
                conn.close()
            if status >= 400:
                raise HTTPError(url + path, status, reason, res_headers, BytesIO(raw))
            return raw, res_headers

    def request(self, path, method="GET", body=None, binary=False):
        url = self.settings.jetson_bridge_url.rstrip("/")
        parsed = urlsplit(url)
        token = self.settings.jetson_bridge_token.get_secret_value()
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or len(token) < 32:
            raise ValueError("Invalid bridge URL or missing backend-only token")
        headers={"Authorization": "Bearer "+token}
        if path == "/snapshot" and method == "GET" and not binary:
            headers["Accept-Encoding"] = "gzip"
        if body is not None:
            headers["Content-Type"]="application/json"
        payload = json.dumps(body, allow_nan=False).encode() if body is not None else None
        if self.opener.open == self._default_opener_open:
            raw, res_headers = self._keepalive_request(url, parsed, path, method, payload, headers)
        else:
            req = Request(url+path, data=payload, headers=headers, method=method)
            with self.opener.open(req, timeout=self.settings.bridge_timeout) as response:
                raw = response.read(3_000_001)
                res_headers = response.headers
        if len(raw) > 3_000_000:
            raise ValueError("Bridge response exceeds size limit")
        if not binary and res_headers.get("Content-Encoding", "").lower() == "gzip":
            with gzip.GzipFile(fileobj=BytesIO(raw)) as packed:
                raw = packed.read(3_000_001)
            if len(raw) > 3_000_000:
                raise ValueError("Decompressed bridge response exceeds size limit")
        return raw if binary else json.loads(raw)

    def poll(self):
        if self.clock() < self.next_attempt:
            return
        started = self.clock()
        try:
            snap = Snapshot.model_validate(self.request("/snapshot"))
            if snap.source != "live" or abs(datetime.now(timezone.utc).timestamp()-datetime.fromisoformat(snap.timestamp).timestamp()) > 5:
                raise ValueError("Invalid/stale bridge snapshot timestamp")
            for health in snap.sensors.values():
                if health.ageMs is not None:
                    health.ageMs += max(0., self.clock()-started)*1000
            snap.status.controlVerified = bool(self.settings.enable_live_control and snap.control.enabled and snap.control.ready)
            snap.control.enabled = bool(self.settings.enable_live_control and snap.control.enabled)
            snap.control.ready = bool(snap.control.enabled and snap.control.ready)
            if not self.settings.enable_live_control:
                snap.control.reason = "Live control disabled in backend configuration"
            snap.bridge.provider = "jetson_ros"
            snap.bridge.connected = True
            if snap.telemetry:
                nav = snap.telemetry.navigation
                nav.acquireEnabled = bool(self.settings.enable_navigation and snap.status.controlVerified and nav.acquireEnabled)
                nav.goalSubmissionEnabled = bool(self.settings.enable_navigation and snap.status.controlVerified and nav.goalSubmissionEnabled)
            with self.lock:
                self.latest, self.received, self.error = snap, self.clock(), None
            self.backoff = .5
            self.next_attempt = 0.
        except Exception as error:
            # Never expose HTTP headers, credentials, URLs with passwords, or response bodies.
            with self.lock:
                self.latest = None
                self.error = f"Jetson bridge unavailable ({type(error).__name__})"
            self.next_attempt = self.clock()+self.backoff
            self.backoff = min(8., self.backoff*2)

    def cached(self):
        with self.lock:
            latest, received, error = self.latest, self.received, self.error
        age = max(0., self.clock()-received)
        if latest is None or age > 2:
            return self.offline(error or "Jetson bridge response stale"), 0.
        return latest, age * 1000

    def control_snapshot(self):
        latest, elapsed_ms = self.cached()
        sensors = {key: latest.sensors[key].model_copy() for key in CONTROL_SENSORS if key in latest.sensors}
        control = latest.control.model_copy()
        ttls = {k: getattr(self.settings, "control_sensor_ttl_ms", 500) for k in ("imu", "encoders")}
        for key, health in sensors.items():
            age_sensor(key, health, elapsed_ms, ttls)
            control.ready &= health.valid
        return Snapshot(source=latest.source, timestamp=latest.timestamp, status=latest.status,
                        control=control, bridge=latest.bridge, sensors=sensors)

    def snapshot(self):
        latest, elapsed_ms = self.cached()
        snap = latest.model_copy(deep=True)
        ttls = {k: getattr(self.settings, "control_sensor_ttl_ms", 500) for k in ("imu", "encoders")}
        # Account for time in the backend cache without refreshing sensor timestamps.
        for key, health in snap.sensors.items():
            age_sensor(key, health, elapsed_ms, ttls)
            if not health.valid and key in CONTROL_SENSORS:
                snap.control.ready = snap.status.controlVerified = False
            if not health.valid and snap.telemetry and key in ("imu", "encoders", "diagnostics", "localization", "tf", "map"):
                snap.telemetry.navigation.acquireEnabled = False
                snap.telemetry.navigation.goalSubmissionEnabled = False
            if health.valid or snap.telemetry is None:
                continue
            t = snap.telemetry
            if key in ("imu", "lidar", "map"):
                setattr(t, key, None)
            elif key == "keepout":
                t.keepoutMap = None
            elif key == "costmap":
                t.costmap = None
            elif key == "social_paths":
                t.socialTracks = []
            elif key == "fused_markers":
                t.fusedObjects = []
            elif key in ("rgb", "depth"):
                setattr(t.camera,key,False)
                setattr(t.camera,key+"Url",None)
            elif key == "path":
                t.navigation.plannedPath=[]
            elif key == "localization":
                t.navigation.localized=False
                t.navigation.goalSubmissionEnabled=False
            elif key == "encoders":
                t.wheels = []
            elif key == "odom":
                t.velocity = t.odomPose = None
                snap.status.moving = None
            elif key == "feedback":
                t.navigation.distanceRemaining = t.navigation.navigationTime = None
            elif key == "tf":
                t.pose = None
                t.navigation.localized = t.navigation.poseAvailable = False
            elif key == "diagnostics":
                snap.status.hardwareConnected = False
                snap.status.state = "OFFLINE"
                snap.bridge.diagnostics = {}
                snap.control.ready = snap.status.controlVerified = False
                t.navigation.goalSubmissionEnabled = False
        return snap

    def offline(self, reason):
        return Snapshot(source="unavailable", timestamp=datetime.now(timezone.utc).isoformat(),
            status=RobotStatus(state="OFFLINE", robot=self.settings.robot_name),
            bridge=BridgeInfo(provider=self.settings.robot_provider, error=reason),
            events=[RobotEvent(id="bridge-offline", time=datetime.now(timezone.utc).isoformat(), level="warning", title="Hardware unavailable", detail=reason)])

    def stop(self):
        try:
            receipt = self.request("/control/stop", method="POST")
            return {"requested": True, "delivered": True, "acknowledged": False, "simulated": False,
                    "stopId": receipt.get("stopId"),
                    "message": "STOP requested at Jetson. Physical STOP unconfirmed; use physical emergency stop."}
        except Exception:
            return {"requested": True, "delivered": False, "acknowledged": False, "simulated": False,
                    "message": "STOP requested; Jetson unreachable. Physical STOP unconfirmed; use physical emergency stop."}
