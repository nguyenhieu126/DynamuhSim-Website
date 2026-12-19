"""Bounded latest-value cache and ROS message conversion, testable without ROS."""
import math
import os
import time
from collections import deque
from datetime import datetime, timezone
from threading import RLock

from backend.app.schemas.robot import (
    BridgeInfo, ControlStatus, Camera, IMU, Lidar, Navigation, NavigationCompletion, OccupancyGrid, Pose, RobotEvent,
    RobotStatus, SensorHealth, Snapshot, Telemetry, Velocity, Wheel,
)

_CONTROL_TTL_SEC = min(5.0, max(0.5, float(os.getenv("PBL6_CONTROL_SENSOR_TTL_SEC", "0.5"))))

TOPICS = {
    "diagnostics": ("/dynamuhsim/diagnostics", "diagnostic_msgs/msg/DiagnosticArray", 3.0),
    "imu": ("/dynamuhsim/imu/data_raw", "sensor_msgs/msg/Imu", _CONTROL_TTL_SEC),
    "encoders": ("/dynamuhsim/joint_states", "sensor_msgs/msg/JointState", _CONTROL_TTL_SEC),
    "lidar": ("/scan", "sensor_msgs/msg/LaserScan", 1.0),
    "odom": ("/odom", "nav_msgs/msg/Odometry", 1.0),
    "map": ("/map", "nav_msgs/msg/OccupancyGrid", 86400.0),
    "tf": ("/tf", "tf2_msgs/msg/TFMessage", 4.0),
    "rgb": ("/camera/camera/color/image_raw", "sensor_msgs/msg/Image", 1.0),
    "depth": ("/camera/camera/depth/image_rect_raw", "sensor_msgs/msg/Image", 1.0),
    "localization": ("/amcl_pose", "geometry_msgs/msg/PoseWithCovarianceStamped", 86400.0),
    "slam_pose": ("/pose", "geometry_msgs/msg/PoseWithCovarianceStamped", 2.0),
    "path": ("/plan", "nav_msgs/msg/Path", 2.0),
    "feedback": ("/navigate_to_pose/_action/feedback", "nav2_msgs/action/NavigateToPose_FeedbackMessage", 2.0),
    "navigation": ("/navigate_to_pose/_action/status", "action_msgs/msg/GoalStatusArray", 3.0),
}
ODOM_TOPICS = ("/odometry/filtered", "/odom", "/wheel/odom")
JOINTS = ["front_left_wheel_joint", "front_right_wheel_joint", "rear_left_wheel_joint", "rear_right_wheel_joint"]
DIAG_KEYS = {"agent_connected", "motor_enabled", "stop_reason", "calibration", "time_sync",
             "imu_initialized", "imu_status", "imu_sample_seq", "imu_age_ms", "encoder_available",
             "applied_pwm_FL", "applied_pwm_FR", "applied_pwm_RL", "applied_pwm_RR", "transport"}


def iso(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def vector(v):
    values = (float(v.x), float(v.y), float(v.z))
    if not all(math.isfinite(x) for x in values):
        raise ValueError("Non-finite vector")
    return values


def euler(q):
    x, y, z, w = (float(getattr(q, axis)) for axis in "xyzw")
    norm = x*x+y*y+z*z+w*w
    if not math.isfinite(norm) or abs(norm-1) > .05:
        raise ValueError("Invalid quaternion")
    return (math.degrees(math.atan2(2*(w*x+y*z), 1-2*(x*x+y*y))),
            math.degrees(math.asin(max(-1., min(1., 2*(w*y-z*x))))),
            math.degrees(math.atan2(2*(w*z+x*y), 1-2*(y*y+z*z))))


def pose(p):
    return Pose(x=p.position.x, y=p.position.y, yaw=euler(p.orientation)[2])


class TelemetryCache:
    def __init__(self, clock=time.monotonic, wall=time.time):
        self.clock, self.wall = clock, wall
        self.lock = RLock()
        self.samples = {}
        self.discovery = {}
        self.nodes = []
        self.ros_ok = False
        self.graph_at = self.clock()
        self.nav2 = False
        self.navigation_result = None
        self.navigation_completions: deque[NavigationCompletion] = deque(maxlen=64)
        self.domain = None
        self.control = ControlStatus()
        self.commanded = None
        self.navigation_enabled = False
        self.navigation_route_ready = False
        self.odom_topic = TOPICS["odom"][0]
        self.radius = .031  # inspected hardware revision; output wheel radius, metres

    def record_navigation_completion(self, completion: NavigationCompletion):
        with self.lock:
            self.navigation_completions.append(completion)

    def invalidate(self, key, reason):
        with self.lock:
            self.samples.pop(key, None)
            self.discovery[key] = reason

    def store(self, key, data, stamp=None, require_stamp=True):
        epoch = None
        if stamp is not None:
            epoch = float(stamp.sec) + float(stamp.nanosec)/1e9
        if epoch is not None and (not math.isfinite(epoch) or epoch > self.wall()+1):
            raise ValueError("Invalid/future ROS timestamp")
        initial_age = max(0., self.wall()-epoch) if epoch and epoch > 0 else 0.
        if require_stamp and (not epoch or epoch <= 0 or epoch > self.wall()+1):
            raise ValueError("Missing/unsynchronized ROS timestamp")
        with self.lock:
            self.samples[key] = (data, self.clock(), initial_age, epoch or self.wall(), "ros" if epoch and epoch > 0 else "receipt")

    def receive(self, key, msg):
        try:
            stamp = getattr(getattr(msg, "header", None), "stamp", None)
            if key == "diagnostics":
                entries = [s for s in msg.status if s.name == "dynamuhsim_base" and s.hardware_id == "esp32-s3"]
                if len(entries) != 1:
                    raise ValueError("Expected ESP32 dynamuhsim_base diagnostics")
                data = {v.key: str(v.value)[:256] for v in entries[0].values if v.key in DIAG_KEYS}
            elif key == "imu":
                orientation = None if msg.orientation_covariance[0] == -1 else euler(msg.orientation)
                data = IMU(acceleration=vector(msg.linear_acceleration), angular=vector(msg.angular_velocity), orientation=orientation)
            elif key == "encoders":
                if len(set(msg.name)) != len(msg.name) or any(n not in msg.name for n in JOINTS):
                    raise ValueError("Missing/duplicate wheel joints")
                data = []
                for label, name in zip(("FL", "FR", "RL", "RR"), JOINTS):
                    i = msg.name.index(name)
                    angular = float(msg.velocity[i])
                    data.append(Wheel(wheel=label, angularVelocity=angular, position=msg.position[i],
                                      rpm=angular*60/(2*math.pi), velocity=angular*self.radius))
            elif key == "lidar":
                if not 0 < len(msg.ranges) <= 20000 or not 0 < msg.range_min < msg.range_max:
                    raise ValueError("Invalid scan bounds")
                ranges = [float(r) if math.isfinite(r) and msg.range_min <= r <= msg.range_max else None for r in msg.ranges]
                data = Lidar(ranges=ranges, min=msg.range_min, max=msg.range_max,
                             rate=1/msg.scan_time if msg.scan_time > 0 else None,
                             nearest=min((r for r in ranges if r is not None), default=None),
                             angleMin=msg.angle_min, angleIncrement=msg.angle_increment, frame=msg.header.frame_id)
            elif key == "odom":
                v = vector(msg.twist.twist.linear)
                a = vector(msg.twist.twist.angular)
                data = (Velocity(vx=v[0], vy=v[1], wz=a[2]), pose(msg.pose.pose))
            elif key == "map":
                info = msg.info
                raw_cells = msg.data
                if msg.header.frame_id != "map" or len(raw_cells) != info.width*info.height or (raw_cells and (min(raw_cells) < -1 or max(raw_cells) > 100)):
                    raise ValueError("Invalid or unsupported map frame/grid")
                cells = raw_cells.tolist() if hasattr(raw_cells, "tolist") else list(raw_cells)
                data = OccupancyGrid(width=info.width, height=info.height, resolution=info.resolution,
                                     origin=pose(info.origin), frame=msg.header.frame_id, cells=cells)
            elif key in ("localization", "slam_pose"):
                covariance = msg.pose.covariance
                if msg.header.frame_id != "map" or len(covariance) != 36 or not all(math.isfinite(x) for x in covariance):
                    raise ValueError("Invalid map localization")
                # Corridor localization retains moderate longitudinal/yaw variance; reject uninitialized particles.
                data = 0 <= covariance[0] <= .60 and 0 <= covariance[7] <= .60 and 0 <= covariance[35] <= .50
            elif key == "path":
                if msg.header.frame_id != "map" or len(msg.poses) > 2000:
                    raise ValueError("Unsupported planned path")
                data = [pose(p.pose) for p in msg.poses]
            elif key == "feedback":
                feedback = msg.feedback
                if not math.isfinite(feedback.distance_remaining) or feedback.distance_remaining < 0:
                    raise ValueError("Invalid navigation feedback")
                data = {"distanceRemaining": feedback.distance_remaining,
                        "navigationTime": feedback.navigation_time.sec + feedback.navigation_time.nanosec/1e9}
            elif key == "navigation":
                # Status is observed, never synthesized from a submitted HTTP request.
                statuses = sorted(msg.status_list, key=lambda s: (s.goal_info.stamp.sec, s.goal_info.stamp.nanosec))
                current = statuses[-1] if statuses else None
                states = {0: "Unknown", 1: "Accepted", 2: "Executing", 3: "Canceling", 4: "Succeeded", 5: "Canceled", 6: "Aborted"}
                data = {"status": states.get(current.status, "Unknown") if current else "No observed goal",
                        "activeGoalId": bytes(current.goal_info.goal_id.uuid).hex() if current and current.status in (1, 2, 3) else None,
                        "cancellation": "Observed canceled" if current and current.status == 5 else "Not confirmed"}
            else:
                return
            self.store(key, data, stamp, require_stamp=key not in ("diagnostics", "navigation", "feedback"))
            with self.lock:
                self.discovery[key] = ""
        except (ValueError, TypeError, AttributeError, IndexError, OverflowError) as error:
            self.invalidate(key, str(error))

    def active_goal_id(self):
        with self.lock:
            sample = self.samples.get("navigation")
            return sample[0].get("activeGoalId") if sample and self.nav2 else None

    def _sample_health(self, key, now, ros_ok):
        sample = self.samples.get(key)
        age = max(0., now - sample[1] + sample[2]) if sample else None
        valid = ros_ok and age is not None and age <= TOPICS[key][2] and not self.discovery.get(key)
        return sample, age, valid

    def sample_reason(self, key, sample, ros_ok):
        return self.discovery.get(key) or (("ROS telemetry loop stalled" if not ros_ok else "Stale data") if sample else "No data received")

    def is_fresh(self, key):
        with self.lock:
            now = self.clock()
            ros_ok = self.ros_ok and now - self.graph_at <= 3
            return self._sample_health(key, now, ros_ok)[2]

    def control_sensors_ready(self):
        with self.lock:
            now = self.clock()
            ros_ok = self.ros_ok and now - self.graph_at <= 3
            if not ros_ok:
                return False
            diag_sample, _, diag_valid = self._sample_health("diagnostics", now, ros_ok)
            if not diag_valid or diag_sample is None:
                return False
            diag = diag_sample[0]
            if diag.get("agent_connected") != "true":
                return False
            if diag.get("encoder_available", "").split(" ")[0] != "ready":
                return False
            if diag.get("imu_initialized") == "false":
                return False
            return (
                self._sample_health("imu", now, ros_ok)[2]
                and self._sample_health("encoders", now, ros_ok)[2]
            )

    def snapshot(self, robot="PBL6-01"):
        with self.lock:
            now = self.clock()
            wall_now = self.wall()
            ros_ok = self.ros_ok and now - self.graph_at <= 3
            odom_topic = self.odom_topic
            nav_result = self.navigation_result
            navigation_completions = list(self.navigation_completions)
            nav_enabled = self.navigation_enabled
            nav_route_ready = self.navigation_route_ready
            nav2_ready = self.nav2
            domain = self.domain
            nodes_snap = self.nodes[:256]
            control_snap = self.control.model_copy(deep=True)
            commanded_snap = self.commanded if self.control.enabled else None
            health, data = {}, {}
            for key, (topic, kind, _) in TOPICS.items():
                sample, age, valid = self._sample_health(key, now, ros_ok)
                resolved_topic = odom_topic if key == "odom" else topic
                health[key] = SensorHealth(available=sample is not None or self.discovery.get(key) == "",
                    valid=valid, updatedAt=iso(sample[3]) if sample else None, timestampSource=sample[4] if sample else "receipt",
                    ageMs=age*1000 if age is not None else None,
                    state="LIVE" if valid else "STALE" if sample else "UNAVAILABLE",
                    reason="OK" if valid else self.sample_reason(key, sample, ros_ok), topic=resolved_topic, type=kind)
                if valid:
                    data[key] = sample[0]
        diag = data.get("diagnostics", {})
        connected = diag.get("agent_connected") == "true"
        # A fresh diagnostic sample is not a fresh IMU/encoder sample.
        if diag and diag.get("encoder_available", "").split(" ")[0] != "ready":
            data.pop("encoders", None)
            health["encoders"].valid = False
            health["encoders"].state = "UNAVAILABLE"
            health["encoders"].reason = "Encoder unavailable or uncalibrated"
        if diag.get("imu_initialized") == "false":
            data.pop("imu", None)
            health["imu"].valid = False
            health["imu"].state = "UNAVAILABLE"
            health["imu"].reason = "IMU not initialized"
        odom = data.get("odom")
        status = RobotStatus(state="STOPPED" if connected else "OFFLINE", robot=robot,
            rosConnected=ros_ok, hardwareConnected=connected, dataState="LIVE" if connected else "OFFLINE",
            moving=bool(any(abs(v) > .001 for v in (odom[0].vx, odom[0].vy, odom[0].wz))) if odom else None)
        nav = dict(data.get("navigation", {}))
        nav.update(data.get("feedback", {}))
        nav["result"] = nav_result
        nav["plannedPath"] = data.get("path", [])
        nav["pathFrame"] = "map" if "path" in data else None
        nav_ready = (nav_enabled and control_snap.ready and connected
                     and nav_route_ready and bool(data.get("localization"))
                     and "tf" in data and "map" in data and nav2_ready)
        nav["acquireEnabled"] = nav_ready and control_snap.state == "STOPPED" and not (data.get("navigation", {}).get("activeGoalId") if nav2_ready else None)
        nav["goalSubmissionEnabled"] = nav_ready and control_snap.state == "AUTONOMOUS"
        camera = Camera(rgb="rgb" in data, depth="depth" in data,
            rgbUrl=f"/api/camera/rgb?v={health['rgb'].updatedAt}" if "rgb" in data else None,
            depthUrl=f"/api/camera/depth?v={health['depth'].updatedAt}" if "depth" in data else None)
        status.controlVerified = control_snap.enabled and control_snap.ready
        status.ownership = control_snap.state.lower() if control_snap.state in ("MANUAL", "AUTONOMOUS") else None
        if control_snap.enabled:
            status.state = control_snap.state
        telemetry = Telemetry(commanded=commanded_snap, velocity=odom[0] if odom else None, odomPose=odom[1] if odom else None,
            camera=camera, pose=data.get("tf"), imu=data.get("imu"), lidar=data.get("lidar"), wheels=data.get("encoders", []), map=data.get("map"),
            navigation=Navigation(mapping="slam_toolbox" in nodes_snap and "map" in data, localized=bool(data.get("localization")), poseAvailable="tf" in data,
                nav2=ros_ok and nav2_ready, **nav))
        errors = [RobotEvent(id=key, time=iso(wall_now), level="warning", title=f"{key}: unavailable",
                   detail=h.reason) for key, h in health.items() if not h.valid]
        return Snapshot(source="live", timestamp=iso(wall_now), status=status, telemetry=telemetry,
            control=control_snap, sensors=health, bridge=BridgeInfo(provider="jetson_ros", connected=True, rosDomainId=domain,
            nodes=nodes_snap, diagnostics=diag), events=errors, navigationCompletions=navigation_completions)
