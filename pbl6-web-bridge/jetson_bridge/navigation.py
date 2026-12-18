"""Nav2 adapter: explicit ownership and readiness gates, no startup goals."""
import math
import secrets
from threading import RLock
from time import monotonic


class NavigationAdapter:
    ACK_TIMEOUT_S = 2.0

    def __init__(self, node, cache, control, enabled=False, pose_node=None, clock=monotonic):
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
        self.clock = clock
        self.pending_until = 0.0
        self.goal_generation = None
        self.retired = False

    def check_pending_timeout(self):
        with self.lock:
            if self.pending and not self.retired and self.clock() >= self.pending_until:
                self.cancel()
                self.cache.navigation_result = 'Nav2 did not acknowledge goal. Manual control can be reacquired.'

    def cancel_if_current(self, generation, reason):
        with self.lock:
            if (self.goal_generation == generation and not self.retired
                    and (self.pending or self.handle is not None)):
                self.cancel()
                self.cache.navigation_result = reason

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
            if self._initialpose_pub.get_subscription_count() == 0:
                raise PermissionError('Waiting for Nav2 to subscribe to initial pose')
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
            self.cache.invalidate("localization", "Waiting for localization after initial pose update")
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
            self.pending_until = self.clock() + self.ACK_TIMEOUT_S
            self.goal_generation = generation
            self.retired = False
            self.cache.navigation_result = None
            try:
                future = client.send_goal_async(goal, feedback_callback=lambda msg: self.cache.receive('feedback', msg))
            except Exception:
                self.pending = False
                self.control.stop('Nav2 goal transport failed')
                raise
            future.add_done_callback(lambda f: self.accepted(f, lease, generation))
            return {'requested': True, 'accepted': False, 'message': 'Awaiting Nav2 acknowledgement'}

    def _stop_goal_owner(self, reason):
        with self.control.lock:
            if self.control.source == 'autonomous' and self.control.generation == self.goal_generation:
                self.control.stop(reason)

    def accepted(self, future, lease, generation):
        with self.lock:
            self.check_pending_timeout()
            try:
                handle = future.result()
            except Exception:
                self.cancel()
                self.cache.navigation_result = 'Nav2 acceptance unavailable. Manual control can be reacquired.'
                return
            self.pending = False
            try:
                if not handle.accepted:
                    self.cache.navigation_result = 'Goal rejected by Nav2'
                    self._stop_goal_owner('Nav2 rejected goal')
                    return
                self.handle = handle
                result = handle.get_result_async()
                with self.control.lock:
                    if not self.retired and self.control.generation == generation and self.control.lease == lease:
                        self.control.authorize_autonomous(lease)
                    else:
                        self.cancel()
                result.add_done_callback(lambda done: self.finished(done, handle))
            except Exception:
                self._stop_goal_owner('Nav2 goal acceptance fault')
                if self.handle is not None:
                    self.cancel()
                self.cache.navigation_result = 'Goal acceptance fault'

    def finished(self, future, handle):
        with self.lock:
            if self.handle is not handle:
                return
            try:
                response = future.result()
            except Exception:
                self.cancel()
                self.cache.navigation_result = 'Nav2 result unavailable. Manual control can be reacquired.'
                return
            outcomes = {4: 'Succeeded', 5: 'Canceled', 6: 'Aborted'}
            if response.status not in outcomes:
                self.cancel()
                self.cache.navigation_result = 'Nav2 result unconfirmed. Manual control can be reacquired.'
                return
            outcome = outcomes[response.status]
            error_code = getattr(getattr(response, 'result', None), 'error_code', 0)
            self.cache.navigation_result = f'{outcome} (Nav2 error {error_code})' if error_code else outcome
            self._stop_goal_owner('Navigation finished; fresh ownership required')
            self.handle = None
            self.cancel_sent = False

    def cancel(self):
        with self.lock:
            self._stop_goal_owner('Navigation cancellation requested')
            self.retired = True
            handle = self.handle
            if handle is None:
                message = 'No accepted goal handle; any pending goal will be canceled on acceptance'
                return {'requested': True, 'acknowledged': False, 'message': message}
            if not self.cancel_sent:
                try:
                    self.cancel_sent = True
                    handle.cancel_goal_async().add_done_callback(lambda future: self.canceled(future, handle))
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
