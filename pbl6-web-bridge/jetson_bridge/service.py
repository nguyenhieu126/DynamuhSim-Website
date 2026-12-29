"""Native authenticated Jetson service. Read-only unless operator activates gates."""
import asyncio
import glob
import gzip
import hmac
import itertools
import json
import logging
import os
import re
import time
import uuid
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from threading import Event, Thread, Lock
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from pydantic import Field, model_validator
from starlette.middleware.gzip import GZipMiddleware
from backend.app.schemas.robot import Model
from .telemetry import GRID_FIELDS, TelemetryCache
from .camera import CameraFrames
from .runtime import ControlRuntime, start_thingsboard, stop_thingsboard


class Claim(Model):
    source: Literal['manual','autonomous']


class Heartbeat(Model):
    lease: str = Field(min_length=32,max_length=128)
    sequence: int = Field(strict=True,ge=1)
    expiresAtMs: float | None = Field(default=None, allow_inf_nan=False)
    expiresAtMonotonicMs: float | None = Field(default=None, allow_inf_nan=False)
    dropSuperseded: bool = False

    @model_validator(mode='after')
    def one_deadline(self):
        if (self.expiresAtMs is None) == (self.expiresAtMonotonicMs is None):
            raise ValueError('Exactly one command deadline is required')
        return self


class Command(Heartbeat):
    vx: float = Field(strict=True)
    vy: float = Field(strict=True)
    wz: float = Field(strict=True)


class Goal(Model):
    lease: str = Field(min_length=32,max_length=128)
    x: float = Field(ge=-100,le=100)
    y: float = Field(ge=-100,le=100)
    yaw: float = Field(ge=-180,le=180)


class PoseEstimate(Model):
    x: float = Field(ge=-100,le=100)
    y: float = Field(ge=-100,le=100)
    yaw: float = Field(ge=-180,le=180)


def flag(name):
    return os.getenv(name, 'false').lower() == 'true'


logger = logging.getLogger(__name__)
GRID_NAMES = frozenset(GRID_FIELDS.values())
# Fields added for the versioned link protocol. Legacy consumers (extra="forbid") never see them.
LINK_FIELDS = {'bootId': True, 'sequence': True, 'link': True, 'lastContactAgeMs': True, 'rttMs': True,
               'clockSkewMs': True, 'sourceTimestamp': True, 'profile': True}
_HAVE_RE = re.compile(r'^[0-9a-f]{1,32}$')
_REQUEST_ID_RE = re.compile(r'^[A-Za-z0-9_-]{8,64}$')


def parse_have(header):
    """`X-PBL6-Grid-Have: map=<ver>,keepoutMap=<ver>` -> {field: ver}. `none` means nothing held."""
    have = {}
    for part in (header or '').split(','):
        name, sep, version = part.strip().partition('=')
        if sep and name in GRID_NAMES and _HAVE_RE.match(version):
            have[name] = version
    return have


def serialize_snapshot(state, have=None, compact=False, meta=None, features=frozenset()):
    """JSON bytes for /snapshot.

    have=None  -> legacy consumer: full grids, no gridVersions, no new metadata fields.
    have=dict  -> versioned consumer: grids whose version the backend already holds are
                  omitted (null) and announced in gridVersions so the backend reuses its copy.
    features   -> fields the backend says it understands; older backends reject unknown ones.
    """
    snap = state.snapshot()
    exclude = {}
    if have is None:
        exclude['gridVersions'] = True
        exclude['bridge'] = LINK_FIELDS
    else:
        if meta is not None:
            snap.bridge.bootId, snap.bridge.sequence = meta
        versions = snap.gridVersions or {}
        skip = {name: True for name in GRID_NAMES if have.get(name) and have.get(name) == versions.get(name)}
        if skip and snap.telemetry is not None:
            exclude['telemetry'] = skip
    unknown = {field: True for feature, field in (('rooms', 'rooms'), ('social', 'socialDecision')) if feature not in features}
    if unknown and snap.telemetry is not None:
        exclude['telemetry'] = {**exclude.get('telemetry', {}), **unknown}
    data = snap.model_dump(mode='json', exclude=exclude or None, exclude_none=compact)
    for item in data.get('navigationCompletions') or ():
        if item.get('status') == 'SUCCEEDED' and item.get('reason') is None:
            item.pop('status', None)
            item.pop('reason', None)
    return json.dumps(data, separators=(',', ':')).encode('utf-8')


class IdempotencyCache:
    """Replay the first outcome of a state-changing POST for a repeated X-Request-ID.

    A lost ACK followed by a client retry must not run claim/command/goal twice (a repeated
    command sequence would otherwise trip 'Sequence must increase' and STOP the robot).
    """

    def __init__(self, size=512, ttl=30.0, clock=time.monotonic):
        self.size, self.ttl, self.clock = size, ttl, clock
        self.lock = Lock()
        self.entries = OrderedDict()
        self.replays = 0

    def run(self, key, fn):
        if key is None:
            return fn()
        now = self.clock()
        with self.lock:
            while self.entries:
                oldest_key, oldest = next(iter(self.entries.items()))
                if now - oldest['at'] <= self.ttl and len(self.entries) < self.size:
                    break
                self.entries.pop(oldest_key)
            entry = self.entries.get(key)
            owner = entry is None
            if owner:
                entry = self.entries[key] = {'at': now, 'done': Event(), 'result': None, 'error': None}
            else:
                self.replays += 1
        if not owner:
            if not entry['done'].wait(timeout=5.0):
                raise HTTPException(409, 'Duplicate request still in progress')
            if entry['error'] is not None:
                raise HTTPException(entry['error'].status_code, entry['error'].detail)
            return entry['result']
        try:
            entry['result'] = fn()
            return entry['result']
        except HTTPException as error:
            entry['error'] = error
            raise
        except Exception:
            with self.lock:
                self.entries.pop(key, None)  # transport/internal fault: a retry may run it
            raise
        finally:
            entry['done'].set()


class TrafficMetrics:
    """Pure-ASGI counters: requests, status classes and response bytes per route."""

    def __init__(self, app):
        self.app = app
        self.lock = Lock()
        self.routes = {}

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        path = scope.get('path', '')
        route = '/camera' if path.startswith('/camera/') else path
        started = time.perf_counter()
        box = {'status': 500, 'bytes': 0}

        async def counting_send(message):
            if message['type'] == 'http.response.start':
                box['status'] = message['status']
            elif message['type'] == 'http.response.body':
                box['bytes'] += len(message.get('body', b''))
            await send(message)
        try:
            await self.app(scope, receive, counting_send)
        finally:
            ms = (time.perf_counter() - started) * 1000
            with self.lock:
                row = self.routes.setdefault(route, {'requests': 0, 'errors': 0, 'bytes': 0, 'ms_max': 0.0, 'ms_ewma': None})
                row['requests'] += 1
                row['errors'] += box['status'] >= 400
                row['bytes'] += box['bytes']
                row['ms_max'] = max(row['ms_max'], ms)
                row['ms_ewma'] = ms if row['ms_ewma'] is None else row['ms_ewma'] * .9 + ms * .1

    def snapshot(self):
        with self.lock:
            return {route: {**row, 'ms_ewma': round(row['ms_ewma'] or 0, 2), 'ms_max': round(row['ms_max'], 2)}
                    for route, row in self.routes.items()}


def _host_metrics():
    out = {}
    try:
        out['loadavg'] = os.getloadavg()
    except OSError:
        pass
    try:
        with open('/proc/self/status', encoding='ascii') as fh:
            for line in fh:
                if line.startswith(('VmRSS', 'Threads')):
                    key, value = line.split(':', 1)
                    out[key] = value.strip()
    except OSError:
        pass
    temps = {}
    for zone in range(12):
        base = f'/sys/class/thermal/thermal_zone{zone}'
        try:
            with open(base + '/type', encoding='ascii') as fh:
                name = fh.read().strip()
            with open(base + '/temp', encoding='ascii') as fh:
                temps[name] = int(fh.read().strip()) / 1000
        except (OSError, ValueError):
            break
    if temps:
        out['temperatureC'] = temps
    cpu = os.times()
    out['processCpuS'] = round(cpu.user + cpu.system, 2)
    return out


class HostTemperature:
    """Hottest plausible Jetson thermal zone, read at most every few seconds."""
    EVERY_S = 5.

    def __init__(self, root='/sys/class/thermal', clock=time.monotonic):
        self.root, self.clock, self.read_at, self.value = root, clock, None, None

    def __call__(self):
        now = self.clock()
        if self.read_at is None or now - self.read_at >= self.EVERY_S:
            self.read_at, self.value = now, self.read()
        return self.value

    def read(self):
        found = []
        for path in glob.glob(os.path.join(self.root, 'thermal_zone*', 'temp')):
            try:
                with open(path, encoding='ascii') as handle:
                    celsius = int(handle.read()) / 1000
            except (OSError, ValueError):
                continue  # Powered-down zones (for example an idle GPU) cannot be read.
            if 0 < celsius < 130:
                found.append(celsius)
        return round(max(found), 1) if found else None


def create_app(cache=None, token=None, native=False, runtime=None, cameras=None):
    secret = token if token is not None else os.getenv('PBL6_BRIDGE_TOKEN','')
    if len(secret) < 32:
        raise ValueError('Set a random PBL6_BRIDGE_TOKEN of at least 32 characters')
    enabled = flag('PBL6_ENABLE_LIVE_CONTROL')
    if enabled and not flag('PBL6_SAFETY_ACCEPTED'):
        raise ValueError('Operator must complete safety acceptance before enabling output')
    navigation_enabled = enabled and flag('PBL6_ENABLE_NAVIGATION')
    if enabled and flag('PBL6_AUTO_AUTHORIZE_NAV'):
        raise ValueError('Backend navigation requires explicit downstream authorization')
    state = cache or TelemetryCache()
    control = runtime or ControlRuntime(state)
    frames = cameras or CameraFrames(state)
    requests, rate_lock = deque(maxlen=120), Lock()
    boot_id = uuid.uuid4().hex
    started_at = time.monotonic()
    snapshot_seq = itertools.count(1)
    host_temperature = HostTemperature()
    idempotency = IdempotencyCache()
    # STOP never queues behind snapshot/camera/command work in the shared threadpool.
    stop_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix='pbl6-stop')
    snapshot_stats = {'count': 0, 'ms_ewma': None, 'ms_max': 0.0, 'bytes_ewma': None, 'delta': 0, 'legacy': 0}

    @asynccontextmanager
    async def lifespan(app):
        if not native:
            yield
            return
        import rclpy
        from rclpy.executors import ExternalShutdownException, SingleThreadedExecutor, ShutdownException, TimeoutException
        from .ros_node import RosTelemetryNode
        from .navigation import NavigationAdapter
        rclpy.init()
        node = RosTelemetryNode(state, frames)
        telemetry_executor = SingleThreadedExecutor()
        telemetry_executor.add_node(node)
        telemetry_stop = Event()

        def spin_telemetry():
            # Batch-drain latest-only telemetry callbacks at 40 Hz to keep TF/odom crisp with low CPU.
            while not telemetry_stop.is_set() and rclpy.ok():
                drained = 0
                while drained < 128 and not telemetry_stop.is_set() and rclpy.ok():
                    try:
                        handler, _, _ = telemetry_executor.wait_for_ready_callbacks(timeout_sec=0.0)
                    except TimeoutException:
                        break
                    except (ExternalShutdownException, ShutdownException):
                        return
                    if handler is None:
                        break
                    handler()
                    drained += 1
                telemetry_stop.wait(0.025)
        control_executor = None
        control_thread = None
        if enabled:
            from rclpy.parameter import Parameter
            from dynamuhsim_control.ros_node import CommandOwner, load_control_owner_config
            shared_cfg = load_control_owner_config()

            def cfg(env_key, yaml_key, default):
                raw = os.getenv(env_key)
                if raw is not None and raw != '':
                    return float(raw)
                return float(shared_cfg.get(yaml_key, default))

            limits = (
                cfg('PBL6_MAX_VX', 'max_vx', 0.22),
                cfg('PBL6_MAX_VY', 'max_vy', 0.15),
                cfg('PBL6_MAX_WZ', 'max_wz', 1.20),
            )
            use_supervisor = os.getenv('PBL6_ENABLE_TRAVERSABILITY_SUPERVISOR', 'true').lower() == 'true'
            strict_trav = os.getenv('PBL6_TRAVERSABILITY_STRICT', 'true').lower() == 'true'
            odom_topic = os.getenv('PBL6_TRAVERSABILITY_ODOM_TOPIC', '/odom')
            overrides = [
                Parameter('in_topic', Parameter.Type.STRING, os.getenv('PBL6_CMD_VEL_IN_TOPIC', '/cmd_vel_mux')),
                Parameter('auto_authorize_nav', Parameter.Type.BOOL, flag('PBL6_AUTO_AUTHORIZE_NAV')),
                Parameter('command_timeout_s', Parameter.Type.DOUBLE, cfg('PBL6_COMMAND_TIMEOUT_S', 'command_timeout_s', 0.50)),
                Parameter('enable_traversability_supervisor', Parameter.Type.BOOL, use_supervisor),
                Parameter('traversability.strict', Parameter.Type.BOOL, strict_trav),
                Parameter('traversability.odom_topic', Parameter.Type.STRING, odom_topic),
                Parameter('traversability.caution_scale', Parameter.Type.DOUBLE, cfg('PBL6_TRAVERSABILITY_CAUTION_SCALE', 'traversability.caution_scale', 0.70)),
                Parameter('traversability.floor_memory_timeout', Parameter.Type.DOUBLE, cfg('PBL6_TRAVERSABILITY_FLOOR_MEMORY_TIMEOUT', 'traversability.floor_memory_timeout', 8.0)),
                Parameter('traversability.odom_timeout', Parameter.Type.DOUBLE, cfg('PBL6_TRAVERSABILITY_ODOM_TIMEOUT', 'traversability.odom_timeout', 0.50)),
                Parameter('traversability.ground_timeout', Parameter.Type.DOUBLE, cfg('PBL6_TRAVERSABILITY_GROUND_TIMEOUT', 'traversability.ground_timeout', 1.0)),
                Parameter('traversability.scan_timeout', Parameter.Type.DOUBLE, cfg('PBL6_TRAVERSABILITY_SCAN_TIMEOUT', 'traversability.scan_timeout', 1.0)),
                Parameter('traversability.health_timeout', Parameter.Type.DOUBLE, cfg('PBL6_TRAVERSABILITY_HEALTH_TIMEOUT', 'traversability.health_timeout', 2.5)),
                Parameter('traversability.monitor_timeout', Parameter.Type.DOUBLE, cfg('PBL6_TRAVERSABILITY_MONITOR_TIMEOUT', 'traversability.monitor_timeout', 0.50)),
            ]
            if navigation_enabled and overrides[0].value != '/cmd_vel_mux':
                raise ValueError('Navigation requires the Hardware /cmd_vel_mux input')
            control.node = CommandOwner(enable_output=True, limits=limits, parameter_overrides=overrides)
            control.node.min_vx_active = cfg('PBL6_MIN_VX_ACTIVE', 'min_vx_active', 0.08)
            control.node.min_vy_active = cfg('PBL6_MIN_VY_ACTIVE', 'min_vy_active', 0.10)
            control.node.min_wz_active = cfg('PBL6_MIN_WZ_ACTIVE', 'min_wz_active', 0.45)
            control.node.vx_deadband = cfg('PBL6_VX_DEADBAND', 'vx_deadband', 0.04)
            control.node.vy_deadband = cfg('PBL6_VY_DEADBAND', 'vy_deadband', 0.04)
            control.node.wz_deadband = cfg('PBL6_WZ_DEADBAND', 'wz_deadband', 0.10)
            control.node.preserve_curvature = bool(shared_cfg.get('preserve_curvature', True))
            last_unready_log = [0.0]
            route_cache = [0.0, False, None]
            route_lock = Lock()

            def sensors_ready():
                sensors_ok = state.control_sensors_ready()
                if not sensors_ok:
                    cm_ok, safety_state, ready = False, None, False
                elif not use_supervisor:
                    cm_ok, safety_state, ready = True, 'DISABLED', True
                else:
                    now_m = time.monotonic()
                    with route_lock:
                        if now_m - route_cache[0] >= 0.10:
                            cm_ok_new = node.collision_route_ready()
                            safety_new = control.node.supervisor.evaluate((0., 0., 0.))[0] if cm_ok_new else None
                            route_cache[0], route_cache[1], route_cache[2] = now_m, cm_ok_new, safety_new
                        cm_ok, safety_state = route_cache[1], route_cache[2]
                    ready = cm_ok and safety_state not in ('ODOMETRY_LOST', 'SENSOR_LOST')
                if not ready and time.monotonic() - last_unready_log[0] >= 0.5:
                    last_unready_log[0] = time.monotonic()
                    try:
                        with open('/tmp/jetson_bridge_control.log', 'a', encoding='utf-8') as fh:
                            fh.write(f"{time.time():.3f} UNREADY sensors_ok={sensors_ok} cm_ok={cm_ok} safety={safety_state}\n")
                    except OSError:
                        pass
                return ready
            control.node.readiness_check = sensors_ready
            # Isolate CommandOwner + TraversabilitySupervisor from RGB-D telemetry callbacks.
            control_executor = SingleThreadedExecutor()
            control_executor.add_node(control.node)
            control.navigation = NavigationAdapter(node, state, control.node.policy, navigation_enabled, pose_node=control.node)
            state.navigation_enabled = navigation_enabled
            control.node.create_timer(.2, control.sync)
            control_thread = Thread(target=control_executor.spin, daemon=True)
            control_thread.start()
        frames.start()
        thread = Thread(target=spin_telemetry, daemon=True)
        thread.start()
        thingsboard = start_thingsboard(state, frames=frames)
        try:
            yield
        finally:
            try:
                control.stop()
            finally:
                stop_thingsboard(thingsboard)
            if control.node:
                control.node.close()
            frames.close()
            state.ros_ok = False
            telemetry_stop.set()
            if control_executor:
                control_executor.shutdown(timeout_sec=3)
            if control_thread:
                control_thread.join(timeout=3)
            telemetry_executor.shutdown(timeout_sec=3)
            thread.join(timeout=3)
            if control.node:
                control.node.destroy_node()
            node.destroy_node()
            if rclpy.ok():
                rclpy.shutdown()
            stop_executor.shutdown(wait=False)

    async def auth(request: Request, authorization: str = Header(default='')):
        if not hmac.compare_digest(authorization.encode(),('Bearer '+secret).encode()):
            raise HTTPException(401,'Unauthorized',headers={'WWW-Authenticate':'Bearer'})
        if request.url.path == '/control/stop':
            return
        with rate_lock:
            now = time.monotonic()
            while requests and now-requests[0] >= 1:
                requests.popleft()
            if len(requests) >= 120:
                raise HTTPException(429,'Bridge rate limit exceeded')
            requests.append(now)

    def operation(function, *args):
        try:
            return function(*args)
        except PermissionError as error:
            raise HTTPException(423,str(error)) from error
        except ValueError as error:
            raise HTTPException(422,str(error)) from error

    def once(path, request_id, function, *args):
        key = f'{path}:{request_id}' if request_id and _REQUEST_ID_RE.match(request_id) else None
        return idempotency.run(key, lambda: operation(function, *args))

    app=FastAPI(title='PBL6 Jetson bridge',lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(TrafficMetrics)
    app.state.control=control
    app.state.idempotency=idempotency

    def traffic():
        stack = app.middleware_stack
        while stack is not None and not isinstance(stack, TrafficMetrics):
            stack = getattr(stack, 'app', None)
        return stack.snapshot() if stack is not None else {}

    @app.get('/health',dependencies=[Depends(auth)])
    def health():
        with state.lock:
            ros_ok = state.ros_ok and state.clock() - state.graph_at <= 3
        return {'status':'ok','rosConnected':ros_ok,'physical_control_enabled':enabled,
                'bootId':boot_id,'jetsonMonotonicMs':time.monotonic()*1000,'wallTime':time.time()}

    @app.get('/metrics',dependencies=[Depends(auth)])
    def metrics():
        with state.lock:
            now = state.clock()
            ages = {key: round((now - sample[1] + sample[2]) * 1000, 1) for key, sample in state.samples.items()}
        policy = getattr(control.node, 'policy', None)
        lease = policy.status() if policy is not None else None
        return {'bootId': boot_id, 'uptimeS': round(time.monotonic() - started_at, 1),
                'routes': traffic(), 'snapshot': {k: (round(v, 2) if isinstance(v, float) else v)
                                                  for k, v in snapshot_stats.items()},
                'idempotentReplays': idempotency.replays, 'sensorAgeMs': ages,
                'camera': frames.metrics() if hasattr(frames, 'metrics') else None,
                'control': None if lease is None else {k: lease[k] for k in ('state', 'source', 'ready', 'reason')},
                'host': _host_metrics()}

    @app.get('/ready',dependencies=[Depends(auth)])
    def ready():
        control.sync()
        snap=state.snapshot()
        return {'telemetryReady':snap.status.rosConnected,'deviceReady':snap.status.hardwareConnected,
                'control':snap.control,'navigation':snap.telemetry.navigation if snap.telemetry else None}

    @app.get('/snapshot',dependencies=[Depends(auth)])
    def snapshot(accept_encoding: str = Header(default=''), x_pbl6_grid_have: str | None = Header(default=None),
                 x_pbl6_features: str = Header(default='')):
        control.sync()
        state.temperature = host_temperature()
        have = parse_have(x_pbl6_grid_have) if x_pbl6_grid_have is not None else None
        started = time.perf_counter()
        meta = (boot_id, next(snapshot_seq)) if have is not None else None
        payload = serialize_snapshot(state, have=have, compact=have is not None, meta=meta,
                                     features={name.strip() for name in x_pbl6_features.split(',')})
        ms = (time.perf_counter() - started) * 1000
        snapshot_stats['count'] += 1
        snapshot_stats['delta' if have is not None else 'legacy'] += 1
        snapshot_stats['ms_max'] = max(snapshot_stats['ms_max'], ms)
        snapshot_stats['ms_ewma'] = ms if snapshot_stats['ms_ewma'] is None else snapshot_stats['ms_ewma'] * .9 + ms * .1
        size = float(len(payload))
        snapshot_stats['bytes_ewma'] = size if snapshot_stats['bytes_ewma'] is None else snapshot_stats['bytes_ewma'] * .9 + size * .1
        headers = {'Vary': 'Accept-Encoding', 'Cache-Control': 'no-store'}
        if 'gzip' in {value.strip().lower() for value in accept_encoding.split(',')}:
            payload = gzip.compress(payload, compresslevel=1)
            headers['Content-Encoding'] = 'gzip'
        return Response(payload, media_type='application/json', headers=headers)

    @app.get('/camera/{channel}',dependencies=[Depends(auth)])
    def camera(channel: Literal['rgb','depth']):
        data=frames.read(channel)
        if data is None:
            raise HTTPException(503,'Fresh camera preview unavailable')
        return Response(data,media_type='image/jpeg',headers={'Cache-Control':'no-store'})

    async def run_stop():
        # Dedicated executor: STOP is never queued behind snapshot, camera or command threads.
        return await asyncio.get_running_loop().run_in_executor(stop_executor, control.stop)

    @app.post('/control/stop',dependencies=[Depends(auth)])
    async def stop():
        return await run_stop()

    @app.post('/control/claim',dependencies=[Depends(auth)])
    def claim(body:Claim, x_request_id: str = Header(default='')):
        return once('claim', x_request_id, control.claim, body.source)

    @app.post('/control/command',dependencies=[Depends(auth)])
    def command(body:Command, x_request_id: str = Header(default='')):
        return once('command', x_request_id, control.command, body)

    @app.post('/control/heartbeat',dependencies=[Depends(auth)])
    def heartbeat(body:Heartbeat, x_request_id: str = Header(default='')):
        return once('heartbeat', x_request_id, control.command, body, True)

    @app.post('/navigation/goal',dependencies=[Depends(auth)])
    def goal(body:Goal, x_request_id: str = Header(default='')):
        if not control.navigation:
            raise HTTPException(423,'Navigation disabled')
        return once('goal', x_request_id, control.navigation.submit, body.lease, body.x, body.y, body.yaw)

    @app.post('/navigation/initialpose',dependencies=[Depends(auth)])
    def initial_pose(body:PoseEstimate, x_request_id: str = Header(default='')):
        if not control.navigation or not navigation_enabled:
            raise HTTPException(423,'Navigation disabled')
        return once('initialpose', x_request_id, control.navigation.set_initial_pose, body.x, body.y, body.yaw)

    @app.post('/navigation/cancel',dependencies=[Depends(auth)])
    async def cancel():
        return await run_stop()

    return app


if __name__=='__main__':
    import uvicorn
    import ipaddress
    host=os.getenv('PBL6_BRIDGE_HOST','127.0.0.1')
    address=ipaddress.ip_address(host)
    if address.is_unspecified or not (address.is_private or address.is_loopback):
        raise SystemExit('Bind to loopback or a specific trusted LAN address')
    if os.getenv('ROS_DISTRO')!='jazzy':
        raise SystemExit('Source the verified ROS 2 Jazzy environment')
    uvicorn.run(create_app(native=True),host=host,port=int(os.getenv('PBL6_BRIDGE_PORT','8765')),workers=1,limit_concurrency=32,timeout_keep_alive=30)
