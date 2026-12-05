"""ROS imports are isolated to native Jetson execution; no ROS publishers are created."""
import importlib
import os

import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy, HistoryPolicy
from rclpy.time import Time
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
        self.buffer = Buffer()
        self.listener = None
        self.nav_client = None
        try:
            from rclpy.action import ActionClient
            from nav2_msgs.action import NavigateToPose
            self.nav_client = ActionClient(self, NavigateToPose, "/navigate_to_pose")
        except ImportError:
            pass  # Telemetry remains usable without Nav2 installed.
        self.create_timer(1., self.discover)
        self.create_timer(.2, self.transform)

    def discover(self):
        with self.cache.lock:
            self.cache.ros_ok = rclpy.ok()
            self.cache.graph_at = self.cache.clock()
            self.cache.nodes = sorted(self.get_node_names())[:256]
            self.cache.nav2 = bool(self.nav_client and self.nav_client.server_is_ready())
        for key, (topic, kind, _) in TOPICS.items():
            if key == "tf":
                # Validate both TF topic types before the listener subscribes.
                infos = self.get_publishers_info_by_topic(topic)
                static = self.get_publishers_info_by_topic("/tf_static")
                if infos and all(i.topic_type == kind for i in infos + static):
                    if self.listener is None:
                        dynamic_qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.BEST_EFFORT)
                        static_qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.BEST_EFFORT,
                                                durability=DurabilityPolicy.TRANSIENT_LOCAL)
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
                    self.cache.odom_topic = target_topic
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
                callback = (lambda msg, k=key: self.cameras.submit(k, msg)) if key in ("rgb", "depth") and self.cameras else (lambda msg, k=key: self.cache.receive(k, msg))
                sub = self.create_subscription(cls, target_topic, callback, qos)
                self.subs[key] = (sub, signature)
                with self.cache.lock:
                    self.cache.discovery[key] = ""
            except (ImportError, AttributeError) as error:
                self.cache.invalidate(key, f"Message package unavailable: {type(error).__name__}")

    def transform(self):
        try:
            transform = self.buffer.lookup_transform("map", "base_link", Time())
            tr = transform.transform
            self.cache.store("tf", Pose(x=tr.translation.x, y=tr.translation.y, yaw=euler(tr.rotation)[2]), transform.header.stamp)
            with self.cache.lock:
                self.cache.discovery["tf"] = ""
        except (TransformException, ValueError):
            self.cache.invalidate("tf", "Fresh map → base_link transform unavailable")
