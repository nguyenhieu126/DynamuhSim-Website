"""Native authenticated Jetson service. Read-only unless operator activates gates."""
import asyncio
import gzip
import hmac
import os
import time
from collections import deque
from contextlib import asynccontextmanager
from threading import Event, Thread, Lock
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from pydantic import Field, model_validator
from starlette.middleware.gzip import GZipMiddleware
from backend.app.schemas.robot import Model
from .telemetry import TelemetryCache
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

    app=FastAPI(title='PBL6 Jetson bridge',lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.state.control=control

    @app.get('/health',dependencies=[Depends(auth)])
    def health():
        return {'status':'ok','rosConnected':state.snapshot().status.rosConnected,'physical_control_enabled':enabled}

    @app.get('/ready',dependencies=[Depends(auth)])
    def ready():
        control.sync()
        snap=state.snapshot()
        return {'telemetryReady':snap.status.rosConnected,'deviceReady':snap.status.hardwareConnected,
                'control':snap.control,'navigation':snap.telemetry.navigation if snap.telemetry else None}

    @app.get('/snapshot',dependencies=[Depends(auth)])
    def snapshot(accept_encoding: str = Header(default='')):
        control.sync()
        data = state.snapshot().model_dump(mode='json')
        for item in data.get('navigationCompletions') or ():
            if item.get('status') == 'SUCCEEDED' and item.get('reason') is None:
                item.pop('status', None)
                item.pop('reason', None)
        import json
        payload = json.dumps(data, separators=(',', ':')).encode('utf-8')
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

    @app.post('/control/stop',dependencies=[Depends(auth)])
    def stop():
        return control.stop()

    @app.post('/control/claim',dependencies=[Depends(auth)])
    def claim(body:Claim):
        return operation(control.claim,body.source)

    @app.post('/control/command',dependencies=[Depends(auth)])
    def command(body:Command):
        return operation(control.command,body)

    @app.post('/control/heartbeat',dependencies=[Depends(auth)])
    def heartbeat(body:Heartbeat):
        return operation(control.command,body,True)

    @app.post('/navigation/goal',dependencies=[Depends(auth)])
    def goal(body:Goal):
        if not control.navigation:
            raise HTTPException(423,'Navigation disabled')
        return operation(control.navigation.submit,body.lease,body.x,body.y,body.yaw)

    @app.post('/navigation/initialpose',dependencies=[Depends(auth)])
    def initial_pose(body:PoseEstimate):
        if not control.navigation or not navigation_enabled:
            raise HTTPException(423,'Navigation disabled')
        return operation(control.navigation.set_initial_pose,body.x,body.y,body.yaw)

    @app.post('/navigation/cancel',dependencies=[Depends(auth)])
    def cancel():
        return control.stop()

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
