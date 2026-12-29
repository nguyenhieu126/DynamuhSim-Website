"""Backend provider boundary. No ROS dependencies or hardware command publishers."""
import gzip
import json
import logging
import math
import random
import time
import uuid
from collections import deque
from http.client import HTTPConnection, HTTPSConnection, RemoteDisconnected
from io import BytesIO
from threading import Lock, local
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler
from urllib.parse import urlsplit

from app.schemas.robot import BridgeInfo, RobotEvent, RobotStatus, Snapshot

logger = logging.getLogger(__name__)

CONTROL_SENSORS = ("diagnostics", "imu", "encoders")
SENSOR_TTL_MS = {
    "diagnostics": 3000, "imu": 500, "encoders": 500, "lidar": 1000, "odom": 1000,
    "map": 86400000, "keepout": 86400000, "costmap": 5000, "social_paths": 2000, "social_decision": 1000, "fused_markers": 2000,
    "tf": 4000, "rgb": 3000, "depth": 3000, "navigation": 3000, "localization": 86400000,
    "slam_pose": 2000, "path": 2000, "feedback": 2000, "rooms": 86400000,
}
GRID_FIELDS = ("map", "keepoutMap", "costmap")
# Requests sharing one TCP pool. STOP has its own pool so it never waits for a busy socket.
POOL_OF = {"/snapshot": "snapshot", "/control/stop": "stop", "/metrics": "snapshot", "/health": "snapshot"}
POOL_SIZE = 4
SHORT_OUTAGE_S, SHORT_OUTAGE_RETRY_S = 10., .25


def pool_name(path):
    if path in POOL_OF:
        return POOL_OF[path]
    if path.startswith("/camera/"):
        return "camera"
    if path.startswith(("/control/", "/navigation/")):
        return "control"
    return "snapshot"


def age_sensor(key, health, elapsed_ms, sensor_ttls=None):
    if health.ageMs is not None:
        health.ageMs += elapsed_ms
    ttl_ms = (sensor_ttls or {}).get(key, SENSOR_TTL_MS.get(key, 1000))
    if health.valid and (health.ageMs is None or health.ageMs > ttl_ms):
        health.valid, health.reason, health.state = False, "Stale data", "STALE"


class ClockSkewError(ValueError):
    pass


class LinkMetrics:
    """Backend <-> Jetson bridge link statistics (monotonic clock, bounded memory)."""

    def __init__(self, clock):
        self.clock = clock
        self.lock = Lock()
        self.rtt_ms = deque(maxlen=240)
        self.outcomes = deque(maxlen=40)  # recent poll results, True = success
        self.counters = {"polls": 0, "poll_failures": 0, "consecutive_failures": 0, "disconnects": 0,
                         "reconnects": 0, "bytes_rx": 0, "retries": 0, "bridge_restarts": 0,
                         "grid_full": 0, "grid_reused": 0, "grid_desync": 0, "out_of_order": 0,
                         "stop_attempts": 0, "stop_failures": 0}
        self.errors = {}
        self.requests = {}
        self.last_error = None
        self.last_ok_at = None
        self.offline_since = None
        self.last_reconnect_ms = None
        self.payload_bytes = deque(maxlen=60)

    def count(self, key, value=1):
        with self.lock:
            self.counters[key] = self.counters.get(key, 0) + value

    def request(self, pool, ok, ms):
        with self.lock:
            row = self.requests.setdefault(pool, {"count": 0, "errors": 0, "ms": deque(maxlen=120)})
            row["count"] += 1
            row["errors"] += not ok
            if ok:
                row["ms"].append(ms)

    def poll_ok(self, rtt_s, size):
        with self.lock:
            now = self.clock()
            c = self.counters
            c["polls"] += 1
            if c["consecutive_failures"] and self.offline_since is not None:
                c["reconnects"] += 1
                self.last_reconnect_ms = round((now - self.offline_since) * 1000, 1)
            c["consecutive_failures"] = 0
            self.offline_since = None
            self.last_ok_at = now
            self.rtt_ms.append(rtt_s * 1000)
            self.outcomes.append(True)
            self.payload_bytes.append(size)
            c["bytes_rx"] += size

    def poll_failed(self, error):
        with self.lock:
            c = self.counters
            c["polls"] += 1
            c["poll_failures"] += 1
            if c["consecutive_failures"] == 0:
                c["disconnects"] += 1
                self.offline_since = self.clock()
            c["consecutive_failures"] += 1
            name = type(error).__name__
            self.errors[name] = self.errors.get(name, 0) + 1
            self.last_error = name
            self.outcomes.append(False)

    @staticmethod
    def _pct(values, q):
        if not values:
            return None
        ordered = sorted(values)
        return round(ordered[min(len(ordered) - 1, int(q * (len(ordered) - 1) + .5))], 1)

    def failure_ratio(self):
        with self.lock:
            return (self.outcomes.count(False) / len(self.outcomes)) if self.outcomes else 0.

    def rtt_p95(self):
        with self.lock:
            return self._pct(list(self.rtt_ms)[-40:], .95)

    def summary(self):
        with self.lock:
            rtts = list(self.rtt_ms)
            sizes = list(self.payload_bytes)
            return {
                "counters": dict(self.counters), "errors": dict(self.errors), "lastError": self.last_error,
                "lastSuccessAgeMs": None if self.last_ok_at is None else round((self.clock() - self.last_ok_at) * 1000, 1),
                "lastReconnectMs": self.last_reconnect_ms,
                "rttMs": {"p50": self._pct(rtts, .5), "p95": self._pct(rtts, .95), "p99": self._pct(rtts, .99),
                          "samples": len(rtts)},
                "snapshotBytes": {"avg": round(sum(sizes) / len(sizes)) if sizes else None, "max": max(sizes) if sizes else None},
                "recentFailureRatio": round(self.outcomes.count(False) / len(self.outcomes), 3) if self.outcomes else None,
                "requests": {pool: {"count": row["count"], "errors": row["errors"],
                                    "p50": self._pct(list(row["ms"]), .5), "p95": self._pct(list(row["ms"]), .95)}
                             for pool, row in self.requests.items()},
            }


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
        self._pools = {}
        self.grids = {}  # Telemetry grid field -> (version, OccupancyGrid); grids are never mutated
        self.boot_id = None
        self.sequence = None
        self.metrics = LinkMetrics(clock)
        self.profile_name = getattr(settings, "network_profile", "NORMAL")
        self._local = local()  # per-thread timeout override (STOP retries)

    # ------------------------------------------------------------------ transport
    def _keepalive_request(self, url, parsed, path, method, payload, headers, timeout=None):
        key = (parsed.scheme, parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
        target = parsed.path.rstrip("/") + path
        cls = HTTPSConnection if parsed.scheme == "https" else HTTPConnection
        pool = self._pools.setdefault(pool_name(path), [])
        timeout = timeout or self.settings.bridge_timeout
        # Replaying a request is safe only for GET or for POSTs the bridge deduplicates by request id.
        replay_safe = method == "GET" or "X-Request-ID" in headers
        for attempt in range(2):
            with self._pool_lock:
                conn = next((c for k, c in pool if k == key), None)
                if conn is not None:
                    pool.remove((key, conn))
            reused = conn is not None
            if conn is None:
                conn = cls(key[1], key[2], timeout=timeout)
            elif conn.sock is not None:
                conn.sock.settimeout(timeout)
            conn.timeout = timeout
            try:
                conn.request(method, target, body=payload, headers=headers)
                response = conn.getresponse()
                raw = response.read(3_000_001)
                res_headers = response.headers
                status, reason = response.status, response.reason
            except (RemoteDisconnected, BrokenPipeError, ConnectionResetError):
                conn.close()
                # A pooled keep-alive socket the bridge already closed fails before processing.
                # Retry once only then; a fresh connection failing is a real network error.
                if attempt == 0 and reused and replay_safe:
                    self.metrics.count("retries")
                    continue
                raise
            except Exception:
                conn.close()
                raise
            if len(raw) <= 3_000_000 and str(res_headers.get("Connection", "")).lower() != "close":
                with self._pool_lock:
                    if len(pool) < POOL_SIZE:
                        pool.append((key, conn))
                    else:
                        conn.close()
            else:
                conn.close()
            if status >= 400:
                raise HTTPError(url + path, status, reason, res_headers, BytesIO(raw))
            return raw, res_headers

    def grid_have_header(self):
        if not getattr(self.settings, "bridge_grid_delta", True):
            return None
        with self.lock:
            held = [f"{field}={version}" for field, (version, _) in self.grids.items()]
        return ",".join(held) or "none"

    def request(self, path, method="GET", body=None, binary=False, *, timeout=None, request_id=None):
        url = self.settings.jetson_bridge_url.rstrip("/")
        parsed = urlsplit(url)
        token = self.settings.jetson_bridge_token.get_secret_value()
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or len(token) < 32:
            raise ValueError("Invalid bridge URL or missing backend-only token")
        headers={"Authorization": "Bearer "+token}
        if path == "/snapshot" and method == "GET" and not binary:
            headers["Accept-Encoding"] = "gzip"
            headers["X-PBL6-Features"] = "rooms,social"
            have = self.grid_have_header()
            if have is not None:
                headers["X-PBL6-Grid-Have"] = have
        if method == "POST":
            # One id per logical operation, reused by the transport retry: the bridge replays
            # the first outcome instead of executing claim/command/goal twice.
            headers["X-Request-ID"] = request_id or uuid.uuid4().hex
        if body is not None:
            headers["Content-Type"]="application/json"
        payload = json.dumps(body, allow_nan=False).encode() if body is not None else None
        timeout = timeout or getattr(self._local, "timeout", None)
        started = self.clock()
        ok = False
        try:
            if self.opener.open == self._default_opener_open:
                raw, res_headers = self._keepalive_request(url, parsed, path, method, payload, headers, timeout)
            else:
                req = Request(url+path, data=payload, headers=headers, method=method)
                with self.opener.open(req, timeout=timeout or self.settings.bridge_timeout) as response:
                    raw = response.read(3_000_001)
                    res_headers = response.headers
            ok = True
        finally:
            self.metrics.request(pool_name(path), ok, (self.clock() - started) * 1000)
        if len(raw) > 3_000_000:
            raise ValueError("Bridge response exceeds size limit")
        wire = len(raw)
        if not binary and res_headers.get("Content-Encoding", "").lower() == "gzip":
            with gzip.GzipFile(fileobj=BytesIO(raw)) as packed:
                raw = packed.read(3_000_001)
            if len(raw) > 3_000_000:
                raise ValueError("Decompressed bridge response exceeds size limit")
        if path == "/snapshot":
            self._last_wire_bytes = wire
        return raw if binary else json.loads(raw)

    # ------------------------------------------------------------------ telemetry
    def _merge_grids(self, snap):
        """Re-attach grids the bridge omitted because this backend already holds that version."""
        t = snap.telemetry
        versions = snap.gridVersions
        if t is None or versions is None:
            if versions is None:
                self.grids.clear()  # legacy bridge: always full grids
            return
        for field in GRID_FIELDS:
            version = versions.get(field)
            grid = getattr(t, field)
            if version is None:
                continue
            if grid is not None:
                self.grids[field] = (version, grid)
                self.metrics.count("grid_full")
                continue
            held = self.grids.get(field)
            if held is not None and held[0] == version:
                setattr(t, field, held[1])
                self.metrics.count("grid_reused")
            else:
                # Desync (should not happen): show nothing rather than a wrong map; the next
                # poll no longer announces this version, so the bridge resends the full grid.
                self.grids.pop(field, None)
                versions.pop(field, None)
                self.metrics.count("grid_desync")

    def poll(self):
        if self.clock() < self.next_attempt:
            return
        started = self.clock()
        wall_sent = time.time()
        self._last_wire_bytes = 0
        try:
            snap = Snapshot.model_validate(self.request("/snapshot"))
            wall_received = time.time()
            if snap.source != "live":
                raise ValueError("Invalid bridge snapshot source")
            source_time = datetime.fromisoformat(snap.timestamp).timestamp()
            # NTP-style estimate: the bridge stamped the snapshot between send and receive.
            skew = source_time - (wall_sent + wall_received) / 2
            if abs(skew) > getattr(self.settings, "bridge_max_clock_skew_s", 5.):
                raise ClockSkewError(f"Jetson/backend clock skew {skew:+.1f} s")
            bridge = snap.bridge
            if bridge.bootId:
                if self.boot_id is not None and bridge.bootId != self.boot_id:
                    self.metrics.count("bridge_restarts")
                    logger.warning("Jetson bridge restarted (boot %s -> %s)", self.boot_id[:8], bridge.bootId[:8])
                    self.sequence = None
                elif bridge.sequence is not None and self.sequence is not None and bridge.sequence <= self.sequence:
                    self.metrics.count("out_of_order")
                    raise ValueError("Out-of-order bridge snapshot")
                self.boot_id, self.sequence = bridge.bootId, bridge.sequence
            self._merge_grids(snap)
            rtt = max(0., self.clock()-started)
            for health in snap.sensors.values():
                if health.ageMs is not None:
                    health.ageMs += rtt*1000
            snap.status.controlVerified = bool(self.settings.enable_live_control and snap.control.enabled and snap.control.ready)
            snap.control.enabled = bool(self.settings.enable_live_control and snap.control.enabled)
            snap.control.ready = bool(snap.control.enabled and snap.control.ready)
            if not self.settings.enable_live_control:
                snap.control.reason = "Live control disabled in backend configuration"
            snap.bridge.provider = "jetson_ros"
            snap.bridge.connected = True
            snap.bridge.rttMs = round(rtt * 1000, 1)
            snap.bridge.clockSkewMs = round(skew * 1000, 1)
            # Browser freshness checks compare against the backend clock (same host as the UI),
            # so restamp with backend receipt time and keep the Jetson stamp for diagnostics.
            snap.bridge.sourceTimestamp = snap.timestamp
            snap.timestamp = datetime.fromtimestamp(wall_received, timezone.utc).isoformat()
            if snap.telemetry:
                nav = snap.telemetry.navigation
                nav.acquireEnabled = bool(self.settings.enable_navigation and snap.status.controlVerified and nav.acquireEnabled)
                nav.goalSubmissionEnabled = bool(self.settings.enable_navigation and snap.status.controlVerified and nav.goalSubmissionEnabled)
            with self.lock:
                self.latest, self.received, self.error = snap, self.clock(), None
            self.metrics.poll_ok(rtt, self._last_wire_bytes)
            self.backoff = .5
            self.next_attempt = 0.
        except Exception as error:
            # Never expose HTTP headers, credentials, URLs with passwords, or response bodies.
            # Keep the last good snapshot: cached() serves it as DEGRADED with honest ages until
            # bridge_stale_after_s, then OFFLINE. One lost poll must not flip the UI offline.
            detail = str(error) if isinstance(error, ClockSkewError) else type(error).__name__
            with self.lock:
                self.error = f"Jetson bridge unavailable ({detail})"
            self.metrics.poll_failed(error)
            max_backoff = getattr(self.settings, "bridge_max_backoff_s", 2.)
            with self.lock:
                since_contact = self.clock() - self.received if self.latest is not None else math.inf
            if since_contact < SHORT_OUTAGE_S:
                # Notice a returning link at once: a 2 s pause here outlived the 3 s navigation lease.
                self.next_attempt = self.clock() + SHORT_OUTAGE_RETRY_S
            else:
                self.next_attempt = self.clock() + min(max_backoff, self.backoff) * random.uniform(.8, 1.2)
                self.backoff = min(max_backoff, self.backoff*2)

    def cached(self):
        with self.lock:
            latest, received, error = self.latest, self.received, self.error
        age = max(0., self.clock()-received)
        if latest is None or age >= getattr(self.settings, "bridge_stale_after_s", 3.):
            return self.offline(error or "Jetson bridge response stale"), 0.
        return latest, age * 1000

    def link_state(self):
        with self.lock:
            latest, received, error = self.latest, self.received, self.error
        if latest is None or self.clock() - received >= getattr(self.settings, "bridge_stale_after_s", 3.):
            return "OFFLINE"
        return "LIVE" if error is None else "DEGRADED"

    def control_ttls(self):
        """Snapshot age limits. Diagnostics arrive at ~1 Hz, so one slow poll on top of a normal
        interval exceeded the fixed 3 s and locked control; the Jetson itself still checks 2.5 s."""
        ttl = getattr(self.settings, "control_sensor_ttl_ms", 500)
        return {"imu": ttl, "encoders": ttl, "diagnostics": max(SENSOR_TTL_MS["diagnostics"], ttl)}

    def control_snapshot(self):
        latest, elapsed_ms = self.cached()
        sensors = {key: latest.sensors[key].model_copy() for key in CONTROL_SENSORS if key in latest.sensors}
        control = latest.control.model_copy()
        for key, health in sensors.items():
            age_sensor(key, health, elapsed_ms, self.control_ttls())
            control.ready &= health.valid
        return Snapshot(source=latest.source, timestamp=latest.timestamp, status=latest.status,
                        control=control, bridge=latest.bridge, sensors=sensors)

    @staticmethod
    def _copy_without_grids(latest):
        """Deep copy everything except the (immutable, large) occupancy grids, shared by reference."""
        t = latest.telemetry
        if t is None:
            return latest.model_copy(deep=True)
        grids = {field: getattr(t, field) for field in GRID_FIELDS}
        light = latest.model_copy(update={"telemetry": t.model_copy(update={f: None for f in GRID_FIELDS})})
        snap = light.model_copy(deep=True)
        for field, grid in grids.items():
            setattr(snap.telemetry, field, grid)
        return snap

    def snapshot(self):
        latest, elapsed_ms = self.cached()
        snap = self._copy_without_grids(latest)
        with self.lock:
            error = self.error
        if snap.source == "live":
            snap.bridge.link = "LIVE" if error is None else "DEGRADED"
            snap.bridge.lastContactAgeMs = round(elapsed_ms, 1)
            if error is not None:
                snap.bridge.connected = False
                snap.bridge.error = f"{error}; showing last data from {elapsed_ms/1000:.1f} s ago"
        snap.bridge.profile = self.profile_name
        ttls = self.control_ttls()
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
            elif key == "social_decision":
                t.socialDecision = None
            elif key == "fused_markers":
                t.fusedObjects = []
            elif key in ("rgb", "depth"):
                setattr(t.camera,key,False)
                setattr(t.camera,key+"Url",None)
            elif key == "path":
                t.navigation.plannedPath=[]
            elif key == "rooms":
                t.rooms = []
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
        # gridVersions only names grids actually present, so a client never reuses a stale grid.
        if snap.gridVersions is not None:
            t = snap.telemetry
            snap.gridVersions = {f: v for f, v in snap.gridVersions.items()
                                 if t is not None and getattr(t, f, None) is not None}
        return snap

    def offline(self, reason):
        return Snapshot(source="unavailable", timestamp=datetime.now(timezone.utc).isoformat(),
            status=RobotStatus(state="OFFLINE", robot=self.settings.robot_name),
            bridge=BridgeInfo(provider=self.settings.robot_provider, error=reason, link="OFFLINE"),
            events=[RobotEvent(id="bridge-offline", time=datetime.now(timezone.utc).isoformat(), level="warning", title="Hardware unavailable", detail=reason)])

    def stop(self):
        """Deliver STOP with bounded retries; STOP is idempotent at the Jetson."""
        window = getattr(self.settings, "stop_retry_window_s", 2.5)
        deadline = self.clock() + window
        attempts = 0
        while True:
            attempts += 1
            self.metrics.count("stop_attempts")
            remaining = deadline - self.clock()
            self._local.timeout = max(.3, min(self.settings.bridge_timeout, remaining))
            try:
                receipt = self.request("/control/stop", method="POST")
                return {"requested": True, "delivered": True, "acknowledged": False, "simulated": False,
                        "stopId": receipt.get("stopId"), "attempts": attempts,
                        "message": "STOP requested at Jetson. Physical STOP unconfirmed; use physical emergency stop."}
            except HTTPError as error:
                if error.code in (401, 403):
                    break  # credentials problem: retrying cannot help
            except Exception:
                pass
            finally:
                self._local.timeout = None
            self.metrics.count("stop_failures")
            if attempts >= 3 or self.clock() + .1 >= deadline:
                break
            time.sleep(.1)
        logger.warning("STOP not delivered to Jetson after %d attempt(s)", attempts)
        return {"requested": True, "delivered": False, "acknowledged": False, "simulated": False, "attempts": attempts,
                "message": "STOP requested; Jetson unreachable. Physical STOP unconfirmed; use physical emergency stop."}
