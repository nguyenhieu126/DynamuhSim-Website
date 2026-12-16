"""Nav2 adapter: explicit ownership and readiness gates, no startup goals."""
import math
import secrets
from threading import RLock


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

    def set_initial_pose(self, x, y, yaw):
        with self.lock, self.control.lock:
            if not self.enabled or self.pose_node is None:
                raise PermissionError('Navigation disabled')
            if self.pending or self.handle is not None or self.control.source == 'autonomous':
                raise PermissionError('Stop active navigation before setting initial pose')
            if not all(math.isfinite(v) for v in (x, y, yaw)) or max(abs(x), abs(y)) > 100 or abs(yaw) > 180:
                raise ValueError('Invalid initial pose')
            import time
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
            msg.header.stamp = self.pose_node.get_clock().now().to_msg()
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
            self.cache.navigation_result = None
            try:
                future = client.send_goal_async(goal, feedback_callback=lambda msg: self.cache.receive('feedback', msg))
            except Exception:
                self.pending = False
                self.control.stop('Nav2 goal transport failed')
                raise
            future.add_done_callback(lambda f: self.accepted(f, lease, generation))
            return {'requested': True, 'accepted': False, 'message': 'Awaiting Nav2 acknowledgement'}

    def accepted(self, future, lease, generation):
        with self.lock:
            self.pending = False
            try:
                handle = future.result()
                if not handle.accepted:
                    self.cache.navigation_result = 'Goal rejected by Nav2'
                    self.control.stop('Nav2 rejected goal')
                    return
                self.handle = handle
                handle.get_result_async().add_done_callback(self.finished)
                # STOP/mode switch during async acceptance must cancel, never revive motion.
                if self.control.generation != generation or self.control.lease != lease:
                    self.cancel()
                    return
                self.control.authorize_autonomous(lease)
            except Exception:
                self.control.stop('Nav2 goal acceptance fault')
                self.cache.navigation_result = 'Goal acceptance fault'
                if self.handle is not None:
                    self.cancel()

    def finished(self, future):
        with self.lock:
            try:
                response = future.result()
                outcome = {4: 'Succeeded', 5: 'Canceled', 6: 'Aborted'}.get(response.status, 'Unknown result')
                error_code = getattr(getattr(response, 'result', None), 'error_code', 0)
                self.cache.navigation_result = f'{outcome} (Nav2 error {error_code})' if error_code else outcome
            except Exception:
                self.cache.navigation_result = 'Result unavailable'
            self.handle = None
            self.cancel_sent = False
            self.control.stop('Navigation finished; fresh ownership required')

    def cancel(self):
        with self.lock:
            self.control.stop('Navigation cancellation requested')
            if self.handle is None:
                return {'requested': True, 'acknowledged': False, 'message': 'No accepted goal handle; any pending goal will be canceled on acceptance'}
            if not self.cancel_sent:
                try:
                    self.cancel_sent = True
                    self.handle.cancel_goal_async().add_done_callback(self.canceled)
                except Exception:
                    self.cancel_sent = False
                    self.cache.navigation_result = 'Cancellation request failed'
                    return {'requested': True, 'acknowledged': False, 'message': 'Cancellation request failed'}
            return {'requested': True, 'acknowledged': False, 'message': 'Awaiting Nav2 cancellation acknowledgement'}

    def canceled(self, future):
        try:
            self.cache.navigation_result = 'Cancellation accepted' if future.result().goals_canceling else 'Cancellation rejected/unconfirmed'
        except Exception:
            self.cache.navigation_result = 'Cancellation unconfirmed'
