"""ROS imports are isolated to native Jetson execution; no ROS publishers are created."""
import importlib
import os

import rclpy
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup, ReentrantCallbackGroup
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy, HistoryPolicy
from rclpy.time import Time
from lifecycle_msgs.msg import State
from lifecycle_msgs.srv import GetState
from tf2_ros import Buffer, TransformListener, TransformException

from backend.app.schemas.robot import Pose
from .telemetry import ODOM_TOPICS, TOPICS, euler


class RosTelemetryNode(Node):
    def __init__(self, cache, cameras=None):
        super().__init__("pbl6_readonly_bridge")
        self.cache = cache
        self.cameras = cameras
        self.cache.domain = os.getenv("ROS_DOMAIN_ID", "0")
        self.subs = {}
        self.nav_sample_publishers = {}
        self.buffer = Buffer()
        self.listener = None
        self.tf_graph_valid = False
        self.nav_client = None
        self._status_group = ReentrantCallbackGroup()
        self._camera_group = MutuallyExclusiveCallbackGroup()
        self.monitor_client = self.create_client(GetState, '/collision_monitor/get_state', callback_group=self._status_group)
        self.monitor_probe = None
        self.monitor_active_at = None
        self._nav_clients_checked_at = 0.0
        self._nav_clients_clear = False
        try:
            from rclpy.action import ActionClient
            from nav2_msgs.action import NavigateToPose
            self.nav_client = ActionClient(self, NavigateToPose, "/navigate_to_pose", callback_group=self._status_group)
        except ImportError:
            pass  # Telemetry remains usable without Nav2 installed.
        self.create_timer(1., self.discover, callback_group=self._status_group)
        self.create_timer(.2, self.transform, callback_group=self._status_group)
        self.create_timer(1.5, self.check_monitor, callback_group=self._status_group)

    def check_monitor(self):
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
        use_supervisor = os.getenv('PBL6_ENABLE_TRAVERSABILITY_SUPERVISOR', 'true').lower() == 'true'
        if use_supervisor:
            if not self.collision_route_ready():
                return False
        elif self.monitor_active_at is None or self.cache.clock() - self.monitor_active_at > 15.0:
            return False
        twist = 'geometry_msgs/msg/Twist'
        for topic, node in (('/cmd_vel_smoothed', 'velocity_smoother'), ('/cmd_vel_mux', 'command_multiplexer')):
            infos = self.get_publishers_info_by_topic(topic)
            if [(i.node_namespace, i.node_name, i.topic_type) for i in infos] != [('/', node, twist)]:
                return False
        if not use_supervisor:
            checked = self.get_publishers_info_by_topic('/cmd_vel_nav_checked')
            raw = self.get_subscriptions_info_by_topic('/cmd_vel_smoothed')
            mux = self.get_subscriptions_info_by_topic('/cmd_vel_nav_checked')
            def endpoint(info):
                return info.node_namespace, info.node_name, info.topic_type
            monitor = ('/', 'collision_monitor', twist)
            if ([endpoint(info) for info in checked] != [monitor]
                    or not any(endpoint(info) == monitor for info in raw)
                    or not any(endpoint(info) == ('/', 'command_multiplexer', twist) for info in mux)):
                return False
        allowed_cmd_vel = {('/', 'docking_server', twist)}
        cmd_vel_pubs = [(i.node_namespace, i.node_name, i.topic_type) for i in self.get_publishers_info_by_topic('/cmd_vel')]
        if any(pub not in allowed_cmd_vel for pub in cmd_vel_pubs):
            return False
        if any(self.get_publishers_info_by_topic(topic) for topic in ('/cmd_vel_teleop', '/cmd_vel_web')):
            return False
        now_m = self.cache.clock()
        if now_m - self._nav_clients_checked_at < 3.0:
            return self._nav_clients_clear
        nav_clients = {(self.get_name(), self.get_namespace()), ('bt_navigator', '/'), ('waypoint_follower', '/'), ('docking_server', '/')}
        try:
            clear = not any(action == '/navigate_to_pose'
                            for name, namespace in self.get_node_names_and_namespaces()
                            if (name, namespace) not in nav_clients
                            for action, _ in get_action_client_names_and_types_by_node(self, name, namespace))
            self._nav_clients_checked_at = now_m
            self._nav_clients_clear = clear
            return clear
        except Exception:
            self._nav_clients_clear = False
            return False  # A changing graph must be rediscovered before authorizing Auto.

    def discover(self):
        with self.cache.lock:
            self.cache.ros_ok = rclpy.ok()
            self.cache.graph_at = self.cache.clock()
            self.cache.nodes = sorted(self.get_node_names())[:256]
            self.cache.nav2 = bool(self.nav_client and self.nav_client.server_is_ready())
            self.cache.navigation_route_ready = self.cache.nav2 and self.cache.navigation_enabled and self.navigation_route_ready()
        for key, (topic, kind, _) in TOPICS.items():
            if key == "tf":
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
            else:
                infos = self.get_publishers_info_by_topic(topic)
            if not infos or any(info.topic_type != kind for info in infos):
                reason = "Publisher unavailable" if not infos else f"Topic type mismatch; expected {kind}"
                self.cache.invalidate(key, reason)
                self.nav_sample_publishers.pop(key, None)
                if key in self.subs:
                    self.destroy_subscription(self.subs.pop(key)[0])
                continue
            # Use offered durability/reliability for latched maps/action status, best effort for sensors.
            transient = all(i.qos_profile.durability == DurabilityPolicy.TRANSIENT_LOCAL for i in infos)
            reliable = transient and all(i.qos_profile.reliability == ReliabilityPolicy.RELIABLE for i in infos)
            if key in ("map", "localization"):
                publishers = frozenset(bytes(info.endpoint_gid) for info in infos)
                with self.cache.lock:
                    if key == "map":
                        self.cache.latched_map = transient
                    if self.nav_sample_publishers.get(key) != publishers:
                        self.cache.invalidate(key, "Waiting for current publisher")
                        self.nav_sample_publishers[key] = publishers
            signature = (target_topic, transient, reliable,
                         self.nav_sample_publishers.get(key))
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
                callback = (lambda msg, k=key: self.cameras.submit(k, msg)) if key in ("rgb", "depth") and self.cameras else (lambda msg, k=key: self.cache.receive(k, msg))
                sub = self.create_subscription(
                    cls,
                    target_topic,
                    callback,
                    qos,
                    callback_group=self._camera_group if key in ("rgb", "depth") else self._status_group,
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
            transform = self.buffer.lookup_transform("map", "base_link", Time())
            tr = transform.transform
            self.cache.store("tf", Pose(x=tr.translation.x, y=tr.translation.y, yaw=euler(tr.rotation)[2]), transform.header.stamp)
            with self.cache.lock:
                self.cache.discovery["tf"] = ""
        except (TransformException, ValueError):
            self.cache.invalidate("tf", "Fresh map → base_link transform unavailable")
