"""Nav2 adapter: explicit ownership and readiness gates, no startup goals."""
import logging
import math
import secrets
import time
from datetime import datetime, timezone
from threading import RLock

from backend.app.schemas.robot import NavigationCompletion, Pose

logger = logging.getLogger(__name__)


class NavigationAdapter:
    def __init__(self, node, cache, control, enabled=False, pose_node=None):
        self.node, self.cache, self.control, self.enabled = node, cache, control, enabled
        self.pose_node = pose_node
        self._initialpose_pub = None
        if enabled and pose_node is not None and hasattr(pose_node, 'create_publisher'):
            try:
                from geometry_msgs.msg import PoseWithCovarianceStamped
                self._initialpose_pub = pose_node.create_publisher(PoseWithCovarianceStamped, '/initialpose', 10)
            except Exception:
                pass
        self.handle, self.pending, self.lock = None, False, RLock()
        self.cancel_sent = False
        self.cancel_at = None  # monotonic time of the first cancel request for the current goal
        self.ended_lease = None  # lease of the goal that just ended by itself (not STOP/cancel)

    def set_initial_pose(self, x, y, yaw):
        with self.lock, self.control.lock:
            if not self.enabled or self.pose_node is None:
                raise PermissionError('Navigation disabled')
            if self.pending or self.handle is not None or self.control.source == 'autonomous':
                raise PermissionError('Stop active navigation before setting initial pose')
            if not all(math.isfinite(v) for v in (x, y, yaw)) or max(abs(x), abs(y)) > 100 or abs(yaw) > 180:
                raise ValueError('Invalid initial pose')
            from geometry_msgs.msg import PoseWithCovarianceStamped
            if self._initialpose_pub is None:
                self._initialpose_pub = self.pose_node.create_publisher(
                    PoseWithCovarianceStamped, '/initialpose', 10
                )
            deadline = time.monotonic() + 0.5
            while self._initialpose_pub.get_subscription_count() == 0 and time.monotonic() < deadline:
                time.sleep(0.02)
            msg = PoseWithCovarianceStamped()
            msg.header.frame_id = 'map'
            # Zero stamp (matching RViz2 2D Pose Estimate) asks TF2 for the latest
            # odom->base transform instead of failing future extrapolation against 5 Hz ICP odom.
            msg.header.stamp.sec = 0
            msg.header.stamp.nanosec = 0
            msg.pose.pose.position.x = float(x)
            msg.pose.pose.position.y = float(y)
            angle = math.radians(yaw) / 2.0
            msg.pose.pose.orientation.z = math.sin(angle)
            msg.pose.pose.orientation.w = math.cos(angle)
            cov = [0.0] * 36
            cov[0] = 0.20
            cov[7] = 0.20
            cov[35] = 0.06
            msg.pose.covariance = cov
            self._initialpose_pub.publish(msg)
            logger.info("Published /initialpose (x=%.2f, y=%.2f, yaw=%.0f deg, subs=%d)",
                        x, y, yaw, self._initialpose_pub.get_subscription_count())
            self.cache.navigation_result = None
            return {'accepted': True, 'message': f'Initial pose published ({x:.2f}, {y:.2f}, {yaw:.0f}°)'}

    def submit(self, lease, x, y, yaw):
        with self.lock, self.control.lock:
            self.control.output()
            if (self.control.source != 'autonomous' or not self.control.lease
                    or not secrets.compare_digest(lease, self.control.lease)):
                raise PermissionError('Fresh autonomous lease required')
            snap = self.cache.snapshot()
            client = self.node.nav_client
            if not self.enabled or not client or not client.server_is_ready() or not snap.telemetry.navigation.goalSubmissionEnabled:
                raise PermissionError('Navigation/localization/safety readiness unverified')
            if self.pending or self.handle is not None:
                raise PermissionError('Cancel/finish current goal first')
            if not all(math.isfinite(v) for v in (x, y, yaw)) or max(abs(x), abs(y)) > 100 or abs(yaw) > 180:
                raise ValueError('Invalid goal')
            from nav2_msgs.action import NavigateToPose
            goal = NavigateToPose.Goal()
            goal.pose.header.frame_id = 'map'
            goal.pose.header.stamp = self.node.get_clock().now().to_msg()
            goal.pose.pose.position.x, goal.pose.pose.position.y = float(x), float(y)
            angle = math.radians(yaw)/2
            goal.pose.pose.orientation.z, goal.pose.pose.orientation.w = math.sin(angle), math.cos(angle)
            generation = self.control.generation
            self.pending = True
            self.cancel_at = None
            self.cache.navigation_result = None
            self.cache.invalidate('feedback', 'Waiting for the first feedback of the new goal')
            try:
                future = client.send_goal_async(goal, feedback_callback=lambda msg: self.cache.receive('feedback', msg))
            except Exception:
                self.pending = False
                self.control.stop('Nav2 goal transport failed')
                raise
            target = Pose(x=x, y=y, yaw=yaw)
            future.add_done_callback(lambda f: self.accepted(f, lease, generation, target))
            return {'requested': True, 'accepted': False, 'message': 'Awaiting Nav2 acknowledgement'}

    def accepted(self, future, lease, generation, target):
        with self.lock:
            self.pending = False
            result_future = None
            authorized = False
            try:
                handle = future.result()
                if not handle.accepted:
                    self.cache.navigation_result = 'Goal rejected by Nav2'
                    self.control.stop('Nav2 rejected goal')
                    return
                self.handle = handle
                started_at = datetime.now(timezone.utc)
                result_future = handle.get_result_async()
                # STOP/mode switch during async acceptance must cancel, never revive motion.
                if self.control.generation != generation or self.control.lease != lease:
                    self.cancel()
                    return
                self.control.authorize_autonomous(lease)
                authorized = True
            except Exception:
                self.control.stop('Nav2 goal acceptance fault')
                self.cache.navigation_result = 'Goal acceptance fault'
                if self.handle is not None:
                    self.cancel()
            finally:
                # Register after the ownership decision: some futures invoke a callback
                # immediately if Nav2 has already returned a result.
                if result_future is not None:
                    try:
                        result_future.add_done_callback(lambda f: self.finished(
                            f, handle, lease, generation, target, started_at, authorized))
                    except Exception:
                        self.control.stop('Nav2 result callback registration fault')
                        self.cache.navigation_result = 'Result unavailable'
                        if self.handle is handle:
                            self.cancel()

    def finished(self, future, handle, lease, generation, target, started_at, authorized):
        completion = None
        with self.lock, self.control.lock:
            if self.handle is not handle:
                return
            try:
                response = future.result()
                outcome = {4: 'Succeeded', 5: 'Canceled', 6: 'Aborted'}.get(response.status, 'Unknown result')
                error_code = getattr(getattr(response, 'result', None), 'error_code', 0)
                self.cache.navigation_result = f'{outcome} (Nav2 error {error_code})' if error_code else outcome
                self.control.output()
                if (response.status == 4 and response.result is not None and error_code == 0
                        and authorized and not self.cancel_sent
                        and self.control.generation == generation and self.control.lease == lease
                        and self.control.source == 'autonomous' and self.control.auto_authorized
                        and self.control.ready):
                    completion = NavigationCompletion(goalId=bytes(handle.goal_id.uuid).hex(),
                        startedAt=started_at, completedAt=datetime.now(timezone.utc), goal=target,
                        status='SUCCEEDED')
                elif (response.status == 6 and authorized and not self.cancel_sent
                        and self.control.generation == generation and self.control.lease == lease):
                    completion = NavigationCompletion(goalId=bytes(handle.goal_id.uuid).hex(),
                        startedAt=started_at, completedAt=datetime.now(timezone.utc), goal=target,
                        status='ABORTED', reason=self.cache.navigation_result)
            except Exception:
                self.cache.navigation_result = 'Result unavailable'
            self.handle = None
            self.cancel_sent = False
            self.cancel_at = None
            if self.control.lease == lease:
                self.ended_lease = lease
            self.control.stop('Navigation finished; fresh ownership required')
        if completion is not None:
            try:
                self.cache.record_navigation_completion(completion)
            except Exception as error:
                logger.warning("Navigation completion unavailable (%s)", type(error).__name__)

    def abandon_stuck(self, after=5.):
        """Forget a goal whose cancellation Nav2 never confirmed (crashed or restarted action server).

        It blocked every later claim, manual included, until the bridge restarted. The old goal still
        cannot move the robot: Nav2 output needs an autonomous lease authorized for a new goal."""
        with self.lock:
            if not self.pending and self.handle is None:
                return True
            if self.control.lease or self.cancel_at is None or time.monotonic() - self.cancel_at < after:
                return False
            logger.warning("Nav2 did not confirm cancellation within %.0f s; releasing the old goal", after)
            self.handle, self.pending, self.cancel_sent, self.cancel_at = None, False, False, None
            self.cache.navigation_result = 'Cancellation unconfirmed'
            return True

    def cancel(self, reason='Navigation cancellation requested'):
        with self.lock:
            # Keep the first cause (for example an expired dead-man) instead of hiding it.
            self.control.stop(reason if self.control.lease else self.control.reason)
            if self.cancel_at is None and (self.pending or self.handle is not None):
                self.cancel_at = time.monotonic()
            if self.handle is None:
                return {'requested': True, 'acknowledged': False, 'message': 'No accepted goal handle; any pending goal will be canceled on acceptance'}
            if not self.cancel_sent:
                try:
                    self.cancel_sent = True
                    handle = self.handle
                    handle.cancel_goal_async().add_done_callback(lambda f: self.canceled(f, handle))
                except Exception:
                    self.cancel_sent = False
                    self.cache.navigation_result = 'Cancellation request failed'
                    return {'requested': True, 'acknowledged': False, 'message': 'Cancellation request failed'}
            return {'requested': True, 'acknowledged': False, 'message': 'Awaiting Nav2 cancellation acknowledgement'}

    def canceled(self, future, handle):
        with self.lock:
            if self.handle is not handle:
                return
            try:
                self.cache.navigation_result = 'Cancellation accepted' if future.result().goals_canceling else 'Cancellation rejected/unconfirmed'
            except Exception:
                self.cache.navigation_result = 'Cancellation unconfirmed'
