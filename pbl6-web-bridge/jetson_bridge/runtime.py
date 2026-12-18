"""HTTP-facing safety facade. Motor ownership remains in the Hardware ROS package."""
import logging
import os
import secrets
import time
import uuid
from backend.app.schemas.robot import ControlStatus, Velocity


class ControlRuntime:
    def __init__(self, cache):
        self.cache, self.node, self.navigation = cache, None, None
        self.stop_id, self.stop_at, self.stop_wall = None, None, None

    def policy(self):
        if self.node is None:
            raise PermissionError('Motor publishing disabled')
        return self.node.policy

    def sync(self):
        if self.node is None:
            return
        policy = self.node.policy
        state = policy.status()
        nav_active = bool(self.navigation and (self.navigation.pending or self.navigation.handle is not None))
        if nav_active or not hasattr(self.cache, '_sample_health'):
            snapshot = self.cache.snapshot()
            nav = snapshot.telemetry.navigation
            if nav_active:
                handle = self.navigation.handle
                active_goal = self.cache.active_goal_id()
                foreign_goal = bool(handle and active_goal and active_goal != bytes(handle.goal_id.uuid).hex())
                if state['source'] != 'autonomous' or foreign_goal or not (
                        nav.localized and nav.poseAvailable and nav.nav2
                        and self.cache.navigation_route_ready and snapshot.telemetry.map):
                    self.navigation.cancel()
                    state = policy.status()
            reason = state['reason']
            if policy.enabled and not state['ready']:
                blocked = [f"{key}: {snapshot.sensors[key].reason}"
                           for key in ('diagnostics', 'imu', 'encoders')
                           if key in snapshot.sensors and not snapshot.sensors[key].valid]
                if blocked:
                    reason = "Control blocked: " + "; ".join(blocked)
        else:
            reason = state['reason']
            if policy.enabled and not state['ready']:
                with self.cache.lock:
                    now = self.cache.clock()
                    ros_ok = self.cache.ros_ok and now - self.cache.graph_at <= 3
                    blocked = []
                    for key in ('diagnostics', 'imu', 'encoders'):
                        sample, _, valid = self.cache._sample_health(key, now, ros_ok)
                        if not valid:
                            detail = self.cache.sample_reason(key, sample, ros_ok)
                            blocked.append(f"{key}: {detail}")
                    if blocked:
                        reason = "Control blocked: " + "; ".join(blocked)
        zero_observed = False
        with self.cache.lock:
            self.cache.commanded = Velocity(vx=state["velocity"][0], vy=state["velocity"][1], wz=state["velocity"][2])
            sample = self.cache.samples.get('diagnostics')
            if self.stop_at is not None and sample and sample[1] > self.stop_at and sample[4] == "ros" and sample[3] > self.stop_wall and self.cache.clock()-sample[1] < 2.5:
                diag = sample[0]
                zero_observed = all(diag.get('applied_pwm_'+w) == '0' for w in ('FL','FR','RL','RR'))
            self.cache.control = ControlStatus(enabled=policy.enabled, ready=state['ready'], state=state['state'],
                reason=reason, limits=policy.limits, requestedStopId=self.stop_id, outputZeroObserved=zero_observed)

    def stop(self):
        self.stop_id, self.stop_at, self.stop_wall = uuid.uuid4().hex, self.cache.clock(), self.cache.wall()
        if self.navigation:
            self.navigation.cancel()
        if self.node:
            self.node.policy.stop('Operator STOP requested')
        self.sync()
        return {'requested':True,'acknowledged':False,'simulated':False,'stopId':self.stop_id,
                'message':'STOP requested; physical STOP unconfirmed. Use physical emergency stop when needed.'}

    def claim(self, source):
        if self.navigation and (self.navigation.pending or self.navigation.handle is not None):
            raise PermissionError('Prior navigation goal must finish/cancel first')
        policy = self.policy()
        if source == 'autonomous' and not self.cache.snapshot().telemetry.navigation.acquireEnabled:
            raise PermissionError('Navigation/localization/safety readiness unverified')
        token = policy.claim(source)
        self.stop_id = self.stop_at = None
        lease_ms = int(min(1000.0, max(50.0, float(os.getenv('PBL6_MAX_LEASE_MS', '200')))))
        return {'lease': token, 'validForMs': lease_ms, 'source': source,
                'jetsonMonotonicMs': policy.clock() * 1000, 'orderedFrames': True}

    def command(self, body, heartbeat=False):
        policy = self.policy()
        t_enter = time.monotonic()
        reject_line = None
        reject_reason = None
        with policy.lock:
            lock_ms = (time.monotonic() - t_enter) * 1000.0
            policy.output()
            if not policy.lease:
                reason = policy.reason
                reject_line = (
                    f"{time.time():.3f} REJECT seq={getattr(body, 'sequence', None)} hb={heartbeat} "
                    f"reason={reason} lock_ms={lock_ms:.1f} now={policy.clock():.3f} "
                    f"deadline={policy.deadline:.3f} input_at={policy.input_at}\n"
                )
                reject_reason = reason
            else:
                if not secrets.compare_digest(body.lease, policy.lease):
                    raise PermissionError('Invalid or expired ownership')
                if getattr(body, 'dropSuperseded', False) and body.sequence <= policy.sequence:
                    return {'accepted': False, 'superseded': True}
                monotonic_deadline = getattr(body, 'expiresAtMonotonicMs', None)
                now = policy.clock()
                max_lease_s = min(1.0, max(0.05, float(os.getenv('PBL6_MAX_LEASE_MS', '200')) / 1000.0))
                if monotonic_deadline is None:
                    remaining = body.expiresAtMs / 1000 - time.time()
                    max_remaining = max_lease_s + .05  # Legacy payload from an older backend.
                else:
                    remaining = (monotonic_deadline - now * 1000) / 1000
                    max_remaining = max_lease_s
                if not 0 < remaining <= max_remaining:
                    policy.stop('Stale/future command deadline')
                    raise ValueError('Stale/future command deadline')
                if not heartbeat and policy.source != 'manual':
                    raise PermissionError('Manual ownership required')
                if heartbeat:
                    policy.heartbeat(body.lease, body.sequence)
                else:
                    policy.submit(body.lease, body.sequence, (body.vx,body.vy,body.wz))
                # Network age can only shorten the downstream lease.
                policy.deadline = min(policy.deadline, now + remaining)
                return {'accepted': True, 'physicalMotionConfirmed': False,
                        'jetsonMonotonicMs': policy.clock() * 1000}
        logging.getLogger(__name__).warning(reject_line.strip())
        try:
            with open("/tmp/jetson_bridge_control.log", "a", encoding="utf-8") as fh:
                fh.write(reject_line)
        except OSError:
            pass
        if reject_reason in ('Control dead-man expired', 'Connection changed; acquire new lease', 'Publisher conflict'):
            raise PermissionError(reject_reason)
        raise PermissionError('Invalid or expired ownership')


def start_thingsboard(cache):
    """Start the optional telemetry worker; leave native control ownership untouched."""
    if os.getenv("PBL6_THINGSBOARD_ENABLED", "false").strip().lower() != "true":
        return None
    logger = logging.getLogger(__name__)
    try:
        from .thingsboard.config import Config
        from .thingsboard.publisher import Adapter
        from .thingsboard.rpc_handler import RpcHandler

        config = Config.from_env()
        if config.mode != "live":
            logger.warning("ThingsBoard native bridge requires live mode; run the DEMO simulator separately")
            return None
        adapter = Adapter(config, snapshot=cache.snapshot,
                          rpc=RpcHandler(None, enabled=config.rpc_enabled))
        adapter.start()
        return adapter
    except Exception as error:
        logger.warning("ThingsBoard startup unavailable (%s)", type(error).__name__)
        return None


def stop_thingsboard(adapter):
    if adapter is not None:
        try:
            adapter.stop()
        except Exception as error:
            logging.getLogger(__name__).warning("ThingsBoard shutdown failed (%s)", type(error).__name__)
