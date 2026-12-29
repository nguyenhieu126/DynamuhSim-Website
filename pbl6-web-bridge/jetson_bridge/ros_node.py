"""ROS imports are isolated to native Jetson execution; no ROS publishers are created."""
import importlib
import math
import os

import rclpy
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup, ReentrantCallbackGroup
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy, HistoryPolicy
from rclpy.serialization import deserialize_message
from rclpy.time import Time
from lifecycle_msgs.msg import State
from lifecycle_msgs.srv import GetState
from tf2_ros import Buffer, TransformListener, TransformException

from backend.app.schemas.robot import Pose
from .telemetry import ODOM_TOPICS, RGB_TOPICS, TOPICS, euler

_THROTTLE_PERIOD_S = {
    "imu": 0.10,
    "encoders": 0.10,
    "odom": 0.10,
    "lidar": 0.20,
    "path": 0.50,
    "feedback": 0.25,
    "costmap": 2.5,
    "social_paths": 0.25,
    "social_decision": 0.25,
    "fused_markers": 0.25,
}


class RosTelemetryNode(Node):
    def __init__(self, cache, cameras=None):
        super().__init__("pbl6_readonly_bridge")
        self.cache = cache
        self.cameras = cameras
        self.cache.domain = os.getenv("ROS_DOMAIN_ID", "0")
        self.subs = {}
        self.buffer = Buffer()
        self.listener = None
        self.tf_graph_valid = False
        self.nav_client = None
        self._status_group = ReentrantCallbackGroup()
        self._camera_group = MutuallyExclusiveCallbackGroup()
        self._use_supervisor = os.getenv('PBL6_ENABLE_TRAVERSABILITY_SUPERVISOR', 'true').lower() == 'true'
        self._prefer_debug_rgb = os.getenv('PBL6_CAMERA_PREFER_DEBUG', 'true').strip().lower() != 'false'
        self.monitor_client = (
            self.create_client(GetState, '/collision_monitor/get_state', callback_group=self._status_group)
            if self._use_supervisor else None
        )
        self.monitor_probe = None
        self.monitor_active_at = None
        self._nav_clients_checked_at = 0.0
        self._nav_clients_clear = False
        self._route_checked_at = 0.0
        self._route_ready = False
        self._full_discover_at = 0.0
        self._last_rx = {}
        try:
            from rclpy.action import ActionClient
            from nav2_msgs.action import NavigateToPose
            self.nav_client = ActionClient(self, NavigateToPose, "/navigate_to_pose", callback_group=self._status_group)
        except ImportError:
            pass  # Telemetry remains usable without Nav2 installed.
        self.create_timer(1.5, self.discover, callback_group=self._status_group)
        self.create_timer(.25, self.transform, callback_group=self._status_group)
        if self._use_supervisor:
            self.create_timer(4.0, self.check_monitor, callback_group=self._status_group)

    def check_monitor(self):
        if self.monitor_client is None:
            return
        if self.monitor_probe and not self.monitor_probe.done():
            if self.cache.clock() - self.monitor_probe_at <= 2.0:
                return
            self.monitor_probe.cancel()
            self.monitor_probe = None
        if self.monitor_client.service_is_ready():
            self.monitor_probe_at = self.cache.clock()
            self.monitor_probe = self.monitor_client.call_async(GetState.Request())
            self.monitor_probe.add_done_callback(self.monitor_state)

    def monitor_state(self, future):
        if future.cancelled():
            return
        try:
            active = future.result().current_state.id == State.PRIMARY_STATE_ACTIVE
        except Exception:
            active = False
        self.monitor_active_at = self.cache.clock() if active else None

    def collision_route_ready(self):
        if self.monitor_active_at is None or self.cache.clock() - self.monitor_active_at > 15.0:
            return False
        kind = 'geometry_msgs/msg/TwistStamped'
        monitor = ('/', 'collision_monitor', kind)
        incoming = self.get_subscriptions_info_by_topic('/traversability/velocity_limit')
        outgoing = self.get_publishers_info_by_topic('/traversability/collision_checked')
        return (any((i.node_namespace, i.node_name, i.topic_type) == monitor for i in incoming)
                and [(i.node_namespace, i.node_name, i.topic_type) for i in outgoing] == [monitor])

    def navigation_route_ready(self):
        from rclpy.action import get_action_client_names_and_types_by_node
        now_m = self.cache.clock()
        if self._route_ready and now_m - self._route_checked_at < 3.0:
            return True
        use_supervisor = self._use_supervisor
        if use_supervisor and not self.collision_route_ready():
            self._route_ready = False
            return False
        twist = 'geometry_msgs/msg/Twist'
        for topic, node in (('/cmd_vel_smoothed', 'velocity_smoother'), ('/cmd_vel_mux', 'command_multiplexer')):
            infos = self.get_publishers_info_by_topic(topic)
            if [(i.node_namespace, i.node_name, i.topic_type) for i in infos] != [('/', node, twist)]:
                self._route_ready = False
                return False
        allowed_cmd_vel = {('/', 'docking_server', twist)}
        if not use_supervisor:
            allowed_cmd_vel.add(('/', 'collision_monitor', twist))
        cmd_vel_pubs = [(i.node_namespace, i.node_name, i.topic_type) for i in self.get_publishers_info_by_topic('/cmd_vel')]
        if any(pub not in allowed_cmd_vel for pub in cmd_vel_pubs):
            self._route_ready = False
            return False
        if any(self.get_publishers_info_by_topic(topic) for topic in ('/cmd_vel_teleop', '/cmd_vel_web')):
            self._route_ready = False
            return False
        if now_m - self._nav_clients_checked_at < 4.5:
            self._route_ready = self._nav_clients_clear
            self._route_checked_at = now_m
            return self._nav_clients_clear
        nav_clients = {(self.get_name(), self.get_namespace()), ('bt_navigator', '/'), ('waypoint_follower', '/'), ('docking_server', '/'), ('room_marker_node', '/')}
        try:
            clear = True
            for name, namespace in self.get_node_names_and_namespaces():
                if (name, namespace) in nav_clients:
                    continue
                try:
                    actions = get_action_client_names_and_types_by_node(self, name, namespace)
                except Exception:
                    # A transient node (e.g. CLI tool or TF listener refresh) vanished mid-query.
                    continue
                if any(action == '/navigate_to_pose' for action, _ in actions):
                    clear = False
                    break
            self._nav_clients_checked_at = now_m
            self._nav_clients_clear = clear
            self._route_ready = clear
            self._route_checked_at = now_m
            return clear
        except Exception:
            self._nav_clients_clear = False
            self._route_ready = False
            return False  # A changing graph must be rediscovered before authorizing Auto.

    def _on_raw_throttled(self, key, cls, raw_bytes):
        now = self.cache.clock()
        min_period = _THROTTLE_PERIOD_S[key]
        if now - self._last_rx.get(key, 0.0) < min_period:
            return
        self._last_rx[key] = now
        try:
            msg = deserialize_message(raw_bytes, cls)
        except Exception as error:
            self.cache.invalidate(key, f"Deserialization failed: {type(error).__name__}")
            return
        self.cache.receive(key, msg)

    def discover(self):
        now = self.cache.clock()
        full_sweep = (now - self._full_discover_at) >= 4.5
        if full_sweep:
            self._full_discover_at = now
        with self.cache.lock:
            self.cache.ros_ok = rclpy.ok()
            self.cache.graph_at = now
            if full_sweep or not self.cache.nodes:
                self.cache.nodes = sorted(self.get_node_names())[:256]
            self.cache.nav2 = bool(self.nav_client and self.nav_client.server_is_ready())
            self.cache.navigation_route_ready = self.cache.nav2 and self.cache.navigation_enabled and self.navigation_route_ready()
        for key, (topic, kind, _) in TOPICS.items():
            if not full_sweep and key != "tf" and key in self.subs and self.cache.is_fresh(key):
                continue
            if key == "tf":
                if not full_sweep and self.tf_graph_valid and self.listener is not None and self.cache.is_fresh("tf"):
                    continue
                # Validate both TF topic types before the listener subscribes.
                infos = self.get_publishers_info_by_topic(topic)
                static = self.get_publishers_info_by_topic("/tf_static")
                self.tf_graph_valid = bool(infos and all(i.topic_type == kind for i in infos + static))
                if self.tf_graph_valid:
                    if self.listener is None:
                        dynamic_qos = QoSProfile(depth=50, reliability=ReliabilityPolicy.RELIABLE
                            if all(i.qos_profile.reliability == ReliabilityPolicy.RELIABLE for i in infos)
                            else ReliabilityPolicy.BEST_EFFORT)
                        static_qos = QoSProfile(depth=50, reliability=ReliabilityPolicy.RELIABLE
                            if all(i.qos_profile.reliability == ReliabilityPolicy.RELIABLE for i in static)
                            else ReliabilityPolicy.BEST_EFFORT, durability=DurabilityPolicy.TRANSIENT_LOCAL)
                        self.listener = TransformListener(self.buffer, self, qos=dynamic_qos, static_qos=static_qos)
                else:
                    self.cache.invalidate("tf", "TF publisher unavailable or type mismatch")
                continue
            target_topic = topic
            infos = []
            if key == "odom":
                for candidate in ODOM_TOPICS:
                    c_infos = self.get_publishers_info_by_topic(candidate)
                    if c_infos and all(info.topic_type == kind for info in c_infos):
                        target_topic = candidate
                        infos = c_infos
                        break
                if not infos:
                    infos = self.get_publishers_info_by_topic(topic)
                with self.cache.lock:
                    if self.cache.odom_topic != target_topic:
                        self.cache.invalidate(key, "Waiting for selected odometry source")
                        self.cache.odom_topic = target_topic
            elif key == "rgb" and self._prefer_debug_rgb:
                for candidate in RGB_TOPICS:
                    c_infos = self.get_publishers_info_by_topic(candidate)
                    if c_infos and all(info.topic_type == kind for info in c_infos):
                        target_topic = candidate
                        infos = c_infos
                        break
                if not infos:
                    infos = self.get_publishers_info_by_topic(topic)
                with self.cache.lock:
                    if self.cache.rgb_topic != target_topic:
                        self.cache.rgb_topic = target_topic
            else:
                infos = self.get_publishers_info_by_topic(topic)
            if not infos or any(info.topic_type != kind for info in infos):
                reason = "Publisher unavailable" if not infos else f"Topic type mismatch; expected {kind}"
                self.cache.invalidate(key, reason)
                if key in self.subs:
                    self.destroy_subscription(self.subs.pop(key)[0])
                continue
            # Use offered durability/reliability for latched maps/action status, best effort for sensors.
            transient = all(i.qos_profile.durability == DurabilityPolicy.TRANSIENT_LOCAL for i in infos)
            reliable = transient and all(i.qos_profile.reliability == ReliabilityPolicy.RELIABLE for i in infos)
            signature = (target_topic, transient, reliable)
            if key in self.subs and self.subs[key][1] == signature:
                continue
            if key in self.subs:
                self.destroy_subscription(self.subs.pop(key)[0])
            qos = QoSProfile(depth=1, history=HistoryPolicy.KEEP_LAST,
                reliability=ReliabilityPolicy.RELIABLE if reliable else ReliabilityPolicy.BEST_EFFORT,
                durability=DurabilityPolicy.TRANSIENT_LOCAL if transient else DurabilityPolicy.VOLATILE)
            package, namespace, name = kind.split("/")
            try:
                if namespace == "action":
                    cls = getattr(importlib.import_module(f"{package}.action"), "NavigateToPose").Impl.FeedbackMessage
                else:
                    cls = getattr(importlib.import_module(f"{package}.msg"), name)
                use_raw = False
                if key in ("rgb", "depth") and self.cameras:
                    use_raw = True
                    callback = lambda raw, k=key: self.cameras.submit(k, raw)
                elif key in _THROTTLE_PERIOD_S:
                    use_raw = True
                    callback = lambda raw, k=key, c=cls: self._on_raw_throttled(k, c, raw)
                else:
                    callback = lambda msg, k=key: self.cache.receive(k, msg)
                sub = self.create_subscription(
                    cls,
                    target_topic,
                    callback,
                    qos,
                    callback_group=self._camera_group if key in ("rgb", "depth") else self._status_group,
                    raw=use_raw,
                )
                self.subs[key] = (sub, signature)
                with self.cache.lock:
                    self.cache.discovery[key] = ""
            except (ImportError, AttributeError) as error:
                self.cache.invalidate(key, f"Message package unavailable: {type(error).__name__}")

    def transform(self):
        if not self.tf_graph_valid:
            return
        try:
            map_odom = self.buffer.lookup_transform("map", "odom", Time())
            mo = map_odom.transform
            self.cache.set_map_from_odom(mo.translation.x, mo.translation.y, math.radians(euler(mo.rotation)[2]))
        except (TransformException, ValueError):
            pass
        try:
            transform = self.buffer.lookup_transform("map", "base_link", Time())
            tr = transform.transform
            self.cache.store("tf", Pose(x=tr.translation.x, y=tr.translation.y, yaw=euler(tr.rotation)[2]), transform.header.stamp)
            with self.cache.lock:
                self.cache.discovery["tf"] = ""
        except (TransformException, ValueError):
            self.cache.invalidate("tf", "Fresh map → base_link transform unavailable")
