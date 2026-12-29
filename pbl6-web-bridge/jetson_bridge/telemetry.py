"""Bounded latest-value cache and ROS message conversion, testable without ROS."""
import hashlib
import json
import math
import os
import re
from array import array
import time
from collections import deque
from datetime import datetime, timezone
from threading import RLock

from backend.app.schemas.robot import (
    BridgeInfo, ControlStatus, Camera, FusedObject, IMU, Lidar, Navigation, NavigationCompletion, OccupancyGrid, Pose,
    RobotEvent, RobotStatus, Room, SensorHealth, Snapshot, SocialDecision, SocialTrack, Telemetry, Velocity, Wheel,
)

_CONTROL_TTL_SEC = min(5.0, max(0.5, float(os.getenv("PBL6_CONTROL_SENSOR_TTL_SEC", "0.5"))))

TOPICS = {
    "diagnostics": ("/dynamuhsim/diagnostics", "diagnostic_msgs/msg/DiagnosticArray", 3.0),
    "imu": ("/dynamuhsim/imu/data_raw", "sensor_msgs/msg/Imu", _CONTROL_TTL_SEC),
    "encoders": ("/dynamuhsim/joint_states", "sensor_msgs/msg/JointState", _CONTROL_TTL_SEC),
    "lidar": ("/scan", "sensor_msgs/msg/LaserScan", 1.0),
    "odom": ("/odom", "nav_msgs/msg/Odometry", 1.0),
    "map": ("/map", "nav_msgs/msg/OccupancyGrid", 86400.0),
    "keepout": ("/safety/keepout_mask", "nav_msgs/msg/OccupancyGrid", 86400.0),
    "costmap": ("/global_costmap/costmap", "nav_msgs/msg/OccupancyGrid", 5.0),
    "social_paths": ("/social/paths", "visualization_msgs/msg/MarkerArray", 2.0),
    "social_decision": ("/social/decision", "mecanum_social_grid/msg/SocialDecision", 1.0),
    "fused_markers": ("/perception/fused_markers", "visualization_msgs/msg/MarkerArray", 2.0),
    "tf": ("/tf", "tf2_msgs/msg/TFMessage", 4.0),
    "rgb": ("/camera/camera/color/image_raw", "sensor_msgs/msg/Image", 3.0),
    "depth": ("/camera/camera/depth/image_rect_raw", "sensor_msgs/msg/Image", 3.0),
    "localization": ("/amcl_pose", "geometry_msgs/msg/PoseWithCovarianceStamped", 86400.0),
    "slam_pose": ("/pose", "geometry_msgs/msg/PoseWithCovarianceStamped", 2.0),
    "path": ("/plan", "nav_msgs/msg/Path", 2.0),
    "feedback": ("/navigate_to_pose/_action/feedback", "nav2_msgs/action/NavigateToPose_FeedbackMessage", 2.0),
    "navigation": ("/navigate_to_pose/_action/status", "action_msgs/msg/GoalStatusArray", 3.0),
    "rooms": ("/semantic_map/rooms", "std_msgs/msg/String", 86400.0),  # latched JSON, republished on edits
}
ODOM_TOPICS = ("/odometry/filtered", "/odom", "/wheel/odom")
RGB_TOPICS = ("/perception/human_debug_image", "/camera/camera/color/image_raw")
OPTIONAL_TOPICS = frozenset(("keepout", "costmap", "social_paths", "social_decision", "fused_markers", "rooms"))
JOINTS = ["front_left_wheel_joint", "front_right_wheel_joint", "rear_left_wheel_joint", "rear_right_wheel_joint"]
DIAG_KEYS = {"agent_connected", "motor_enabled", "stop_reason", "calibration", "time_sync",
             "imu_initialized", "imu_status", "imu_sample_seq", "imu_age_ms", "encoder_available",
             "applied_pwm_FL", "applied_pwm_FR", "applied_pwm_RL", "applied_pwm_RR", "transport"}


MAX_GRID_CELLS = 65536
# ROS grid key -> Telemetry field name used in Snapshot.gridVersions.
GRID_FIELDS = {"map": "map", "keepout": "keepoutMap", "costmap": "costmap"}


def grid_version(grid) -> str:
    """Content hash of an OccupancyGrid as sent (geometry + int8 cells); equal content => equal id."""
    h = hashlib.blake2b(digest_size=8)
    o = grid.origin
    h.update(f"{grid.width}x{grid.height}@{grid.resolution!r}|{o.x!r},{o.y!r},{o.yaw!r}|{grid.frame}".encode())
    h.update(array("b", grid.cells).tobytes())
    return h.hexdigest()


def _mm(value: float) -> float:
    # Display-only payload precision: 1 mm (LiDAR/plan accuracy is centimetre level).
    return round(float(value), 3)


def _downsample_grid(width: int, height: int, resolution: float, raw_cells):
    """Validate and downsample oversized ROS OccupancyGrids (e.g. 2120x697 school maps) fast."""
    total = width * height
    try:
        import array as _array
        import numpy as np
        if isinstance(raw_cells, _array.array) and raw_cells.typecode == "b":
            arr = np.frombuffer(raw_cells, dtype=np.int8).reshape((height, width))
        else:
            arr = np.asarray(raw_cells, dtype=np.int8).reshape((height, width))
        if arr.size and (int(arr.min()) < -1 or int(arr.max()) > 100):
            raise ValueError("Invalid or unsupported map frame/grid")
        if total <= MAX_GRID_CELLS:
            return width, height, resolution, arr.ravel().tolist()
        stride = max(2, math.ceil(math.sqrt(total / MAX_GRID_CELLS)))
        pad_h = (-height) % stride
        pad_w = (-width) % stride
        if pad_h or pad_w:
            arr = np.pad(arr, ((0, pad_h), (0, pad_w)), mode="constant", constant_values=-1)
        new_h = arr.shape[0] // stride
        new_w = arr.shape[1] // stride
        blocks = arr.reshape(new_h, stride, new_w, stride)
        # Max-pool preserves walls (100), keepout (100), costmap (1..100), and known free (0) over unknown (-1).
        pooled = blocks.max(axis=(1, 3))
        return new_w, new_h, resolution * stride, pooled.ravel().tolist()
    except ImportError:
        if raw_cells and (min(raw_cells) < -1 or max(raw_cells) > 100):
            raise ValueError("Invalid or unsupported map frame/grid")
        if total <= MAX_GRID_CELLS:
            cells = raw_cells.tolist() if hasattr(raw_cells, "tolist") else list(raw_cells)
            return width, height, resolution, cells
        stride = max(2, math.ceil(math.sqrt(total / MAX_GRID_CELLS)))
        new_w = (width + stride - 1) // stride
        new_h = (height + stride - 1) // stride
        out = [-1] * (new_w * new_h)
        for by in range(new_h):
            y0 = by * stride
            y1 = min(height, y0 + stride)
            for bx in range(new_w):
                x0 = bx * stride
                x1 = min(width, x0 + stride)
                best = -1
                for y in range(y0, y1):
                    row_off = y * width
                    for x in range(x0, x1):
                        v = raw_cells[row_off + x]
                        if v > best:
                            best = v
                out[by * new_w + bx] = int(best)
        return new_w, new_h, resolution * stride, out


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


def _wrap_deg(angle: float) -> float:
    return ((angle + 180.0) % 360.0) - 180.0


def pose(p):
    return Pose(x=p.position.x, y=p.position.y, yaw=euler(p.orientation)[2])


class TelemetryCache:
    def __init__(self, clock=time.monotonic, wall=time.time, estimate_imu_orientation=None):
        self.temperature = None  # Jetson temperature in Celsius, filled in by the HTTP service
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
        self.rgb_topic = TOPICS["rgb"][0]
        self.radius = .031  # inspected hardware revision; output wheel radius, metres
        if estimate_imu_orientation is None:
            estimate_imu_orientation = os.getenv("PBL6_IMU_ESTIMATE_ORIENTATION", "false").strip().lower() == "true"
        self.estimate_imu_orientation = bool(estimate_imu_orientation)
        self._imu_rpy = None
        self._imu_rpy_at = None
        self._map_from_odom = None  # (tx, ty, yaw_rad) for converting odom-frame social paths -> map frame
        self.grid_versions = {}  # ROS grid key -> content hash, stored atomically with the sample

    def set_map_from_odom(self, tx: float, ty: float, yaw_rad: float):
        if all(math.isfinite(v) for v in (tx, ty, yaw_rad)):
            with self.lock:
                self._map_from_odom = (float(tx), float(ty), float(yaw_rad))

    def _transform_to_map(self, frame_id: str, x: float, y: float):
        if not (math.isfinite(x) and math.isfinite(y)):
            return None
        if frame_id == "map":
            return (round(float(x), 3), round(float(y), 3))
        if frame_id == "odom":
            with self.lock:
                tf = self._map_from_odom
            if tf is None:
                return None
            tx, ty, yaw = tf
            c, s = math.cos(yaw), math.sin(yaw)
            return (round(tx + c * x - s * y, 3), round(ty + s * x + c * y, 3))
        return None

    def _parse_social_markers(self, msg):
        grouped = {}
        for m in getattr(msg, "markers", []):
            if getattr(m, "action", 0) == 3:  # DELETEALL
                continue
            ns = getattr(m, "ns", "")
            if ns not in ("current", "warming", "history", "forecast", "id"):
                continue
            frame = getattr(getattr(m, "header", None), "frame_id", "") or "odom"
            tid = int(getattr(m, "id", 0))
            row = grouped.setdefault(tid, {"id": tid, "position": None, "history": [], "predicted": [], "warming": False, "held": False})
            if ns == "current":
                pt = self._transform_to_map(frame, float(m.pose.position.x), float(m.pose.position.y))
                if pt is not None:
                    row["position"] = pt
            elif ns == "warming":
                pt = self._transform_to_map(frame, float(m.pose.position.x), float(m.pose.position.y))
                if pt is not None:
                    row["position"] = pt
                    row["warming"] = True
            elif ns == "history":
                pts = [self._transform_to_map(frame, float(p.x), float(p.y)) for p in getattr(m, "points", [])[:64]]
                row["history"] = [p for p in pts if p is not None]
            elif ns == "forecast":
                pts = [self._transform_to_map(frame, float(p.x), float(p.y)) for p in getattr(m, "points", [])[:64]]
                row["predicted"] = [p for p in pts if p is not None]
            elif ns == "id":
                if "STILL" in str(getattr(m, "text", "")):
                    row["held"] = True
        tracks = []
        for tid in sorted(grouped):
            row = grouped[tid]
            pos = row["position"]
            if pos is None:
                if row["predicted"]:
                    pos = row["predicted"][0]
                elif row["history"]:
                    pos = row["history"][-1]
                else:
                    continue
            heading = None
            pred = row["predicted"]
            hist = row["history"]
            if len(pred) >= 2 and math.hypot(pred[-1][0] - pred[0][0], pred[-1][1] - pred[0][1]) >= 0.05:
                heading = round(math.degrees(math.atan2(pred[-1][1] - pred[0][1], pred[-1][0] - pred[0][0])), 1)
            elif len(hist) >= 2 and math.hypot(hist[-1][0] - hist[0][0], hist[-1][1] - hist[0][1]) >= 0.05:
                heading = round(math.degrees(math.atan2(hist[-1][1] - hist[0][1], hist[-1][0] - hist[0][0])), 1)
            tracks.append(SocialTrack(
                id=row["id"], position=pos, history=hist, predicted=pred,
                heading=heading, warming=row["warming"], held=row["held"],
            ))
            if len(tracks) >= 64:
                break
        return tracks

    @staticmethod
    def _parse_social_decision(msg):
        """-1 means "not known" in the message. Fields that older robot workspaces do not have stay empty."""
        def known(name, most=None):
            value = float(getattr(msg, name, -1.0))
            if not math.isfinite(value) or value < 0:
                return None
            return round(value if most is None else min(value, most), 3)
        track = int(getattr(msg, "track_id", 0))
        return SocialDecision(
            action=str(msg.action)[:24], trackId=track if track > 0 else None, timeToMeeting=known("ttc_s"),
            conflict=known("conflict_probability", 1.0), risk=known("risk", 1.0), riskAfter=known("risk_after", 1.0),
            group=bool(getattr(msg, "group", False)), stuckSeconds=known("stuck_s") or 0.0, escape=str(getattr(msg, "escape", ""))[:24])

    def _parse_fused_markers(self, msg):
        grouped = {}
        for m in getattr(msg, "markers", []):
            if getattr(m, "action", 0) == 3:  # DELETEALL
                continue
            ns = getattr(m, "ns", "")
            if ns not in ("fused_body", "fused_velocity", "fused_label"):
                continue
            frame = getattr(getattr(m, "header", None), "frame_id", "") or "odom"
            tid = int(getattr(m, "id", 0))
            if tid < 0:
                continue
            row = grouped.setdefault(tid, {
                "id": tid, "label": "object", "motion": "unknown", "sources": "",
                "position": None, "radius": 0.25, "speed": 0.0, "heading": None, "confidence": None,
            })
            if ns == "fused_body":
                pt = self._transform_to_map(frame, float(m.pose.position.x), float(m.pose.position.y))
                if pt is not None:
                    row["position"] = pt
                sx = float(getattr(getattr(m, "scale", None), "x", 0.5))
                if math.isfinite(sx) and sx > 0:
                    row["radius"] = round(max(0.05, min(5.0, sx * 0.5)), 3)
            elif ns == "fused_velocity":
                pts = getattr(m, "points", [])
                if len(pts) >= 2:
                    p0 = self._transform_to_map(frame, float(pts[0].x), float(pts[0].y))
                    p1 = self._transform_to_map(frame, float(pts[1].x), float(pts[1].y))
                    if p0 is not None and p1 is not None:
                        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
                        spd = math.hypot(dx, dy)
                        if spd >= 0.03:
                            row["speed"] = round(min(20.0, spd), 2)
                            row["heading"] = round(math.degrees(math.atan2(dy, dx)), 1)
            elif ns == "fused_label":
                txt = str(getattr(m, "text", ""))
                if "PERSON" in txt:
                    row["label"] = "person"
                elif "OBJ" in txt:
                    row["label"] = "object"
                if "DYNAMIC" in txt:
                    row["motion"] = "dynamic"
                elif "STATIC" in txt:
                    row["motion"] = "static"
                spd_m = re.search(r"(\d+(?:\.\d+)?)m/s", txt)
                if spd_m:
                    row["speed"] = round(min(20.0, float(spd_m.group(1))), 2)
                br = re.search(r"\[([^\]]+)\]", txt)
                if br:
                    inner = br.group(1).strip()
                    pct = re.search(r"(\d+)%", inner)
                    if pct:
                        row["confidence"] = max(0, min(100, int(pct.group(1))))
                    src = inner.split()[0] if inner else ""
                    if src != "-":
                        row["sources"] = src[:16]
        objects = []
        for tid in sorted(grouped):
            row = grouped[tid]
            if row["position"] is None:
                continue
            objects.append(FusedObject(**row))
            if len(objects) >= 128:
                break
        return objects

    def _estimate_orientation(self, accel, angular):
        ax, ay, az = accel
        gx, gy, gz = angular
        now = self.clock()
        acc_norm = math.sqrt(ax * ax + ay * ay + az * az)
        acc_valid = 2.0 <= acc_norm <= 25.0
        acc_roll = math.degrees(math.atan2(ay, az)) if acc_valid else 0.0
        acc_pitch = math.degrees(math.atan2(-ax, math.hypot(ay, az))) if acc_valid else 0.0
        with self.lock:
            prev = self._imu_rpy
            prev_at = self._imu_rpy_at
            dt = (now - prev_at) if prev_at is not None else -1.0
            if prev is None or dt < 0.0 or dt > 1.0:
                roll = acc_roll if acc_valid else (prev[0] if prev else 0.0)
                pitch = acc_pitch if acc_valid else (prev[1] if prev else 0.0)
                yaw = prev[2] if prev else 0.0
            else:
                roll_g = prev[0] + math.degrees(gx * dt)
                pitch_g = prev[1] + math.degrees(gy * dt)
                if acc_valid:
                    alpha = 0.96
                    # Shortest angular difference prevents wrap artifacts near +/-180 deg.
                    roll = _wrap_deg(roll_g + (1.0 - alpha) * _wrap_deg(acc_roll - roll_g))
                    pitch = max(-90.0, min(90.0, alpha * pitch_g + (1.0 - alpha) * acc_pitch))
                else:
                    roll = _wrap_deg(roll_g)
                    pitch = max(-90.0, min(90.0, pitch_g))
                yaw = _wrap_deg(prev[2] + math.degrees(gz * dt))
            self._imu_rpy = (roll, pitch, yaw)
            self._imu_rpy_at = now
            return self._imu_rpy

    def record_navigation_completion(self, completion: NavigationCompletion):
        with self.lock:
            self.navigation_completions.append(completion)

    def invalidate(self, key, reason):
        with self.lock:
            self.samples.pop(key, None)
            self.discovery[key] = reason

    def store(self, key, data, stamp=None, require_stamp=True, version=None):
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
            if key in GRID_FIELDS:
                if version is None and isinstance(data, OccupancyGrid):
                    version = grid_version(data)
                self.grid_versions[key] = version

    def receive(self, key, msg):
        try:
            stamp = getattr(getattr(msg, "header", None), "stamp", None)
            if key == "diagnostics":
                entries = [s for s in msg.status if s.name == "dynamuhsim_base" and s.hardware_id == "esp32-s3"]
                if len(entries) != 1:
                    raise ValueError("Expected ESP32 dynamuhsim_base diagnostics")
                data = {v.key: str(v.value)[:256] for v in entries[0].values if v.key in DIAG_KEYS}
            elif key == "imu":
                accel = vector(msg.linear_acceleration)
                angular = vector(msg.angular_velocity)
                if msg.orientation_covariance[0] == -1:
                    orientation = self._estimate_orientation(accel, angular) if self.estimate_imu_orientation else None
                else:
                    orientation = euler(msg.orientation)
                data = IMU(acceleration=accel, angular=angular, orientation=orientation)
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
                ranges = [_mm(r) if math.isfinite(r) and msg.range_min <= r <= msg.range_max else None for r in msg.ranges]
                data = Lidar(ranges=ranges, min=msg.range_min, max=msg.range_max,
                             rate=1/msg.scan_time if msg.scan_time > 0 else None,
                             nearest=min((r for r in ranges if r is not None), default=None),
                             angleMin=msg.angle_min, angleIncrement=msg.angle_increment, frame=msg.header.frame_id)
            elif key == "odom":
                v = vector(msg.twist.twist.linear)
                a = vector(msg.twist.twist.angular)
                data = (Velocity(vx=v[0], vy=v[1], wz=a[2]), pose(msg.pose.pose))
            elif key in ("map", "keepout", "costmap"):
                info = msg.info
                raw_cells = msg.data
                if msg.header.frame_id != "map" or len(raw_cells) != info.width*info.height:
                    raise ValueError("Invalid or unsupported map frame/grid")
                w, h, res, cells = _downsample_grid(int(info.width), int(info.height), float(info.resolution), raw_cells)
                data = OccupancyGrid(width=w, height=h, resolution=res,
                                     origin=pose(info.origin), frame=msg.header.frame_id, cells=cells)
            elif key == "social_paths":
                data = self._parse_social_markers(msg)
            elif key == "social_decision":
                data = self._parse_social_decision(msg)
            elif key == "fused_markers":
                data = self._parse_fused_markers(msg)
            elif key in ("localization", "slam_pose"):
                covariance = msg.pose.covariance
                if msg.header.frame_id != "map" or len(covariance) != 36 or not all(math.isfinite(x) for x in covariance):
                    raise ValueError("Invalid map localization")
                # Corridor localization retains moderate longitudinal/yaw variance; reject uninitialized particles.
                data = 0 <= covariance[0] <= .60 and 0 <= covariance[7] <= .60 and 0 <= covariance[35] <= .50
            elif key == "path":
                if msg.header.frame_id != "map" or len(msg.poses) > 2000:
                    raise ValueError("Unsupported planned path")
                data = [Pose(x=_mm(p.pose.position.x), y=_mm(p.pose.position.y),
                             yaw=round(euler(p.pose.orientation)[2], 2)) for p in msg.poses]
            elif key == "feedback":
                feedback = msg.feedback
                if not math.isfinite(feedback.distance_remaining) or feedback.distance_remaining < 0:
                    raise ValueError("Invalid navigation feedback")
                data = {"distanceRemaining": feedback.distance_remaining,
                        "navigationTime": feedback.navigation_time.sec + feedback.navigation_time.nanosec/1e9}
            elif key == "rooms":
                layout = json.loads(msg.data)
                rooms = layout.get("rooms") if isinstance(layout, dict) else None
                if not isinstance(rooms, dict) or layout.get("frame_id") != "map" or len(rooms) > 300:
                    raise ValueError("Unsupported room list")
                data = [Room(name=str(name).strip(), x=_mm(spot.get("x")), y=_mm(spot.get("y")),
                             yaw=round(math.degrees(spot.get("yaw")), 1)) for name, spot in rooms.items()]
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
            self.store(key, data, stamp, require_stamp=key not in ("diagnostics", "navigation", "feedback", "keepout", "costmap", "social_paths", "fused_markers", "rooms"))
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
            rgb_topic = self.rgb_topic
            nav_result = self.navigation_result
            navigation_completions = list(self.navigation_completions)
            nav_enabled = self.navigation_enabled
            nav_route_ready = self.navigation_route_ready
            nav2_ready = self.nav2
            domain = self.domain
            nodes_snap = self.nodes[:256]
            grid_versions = dict(self.grid_versions)
            control_snap = self.control.model_copy(deep=True)
            commanded_snap = self.commanded if self.control.enabled else None
            health, data = {}, {}
            for key, (topic, kind, _) in TOPICS.items():
                sample, age, valid = self._sample_health(key, now, ros_ok)
                resolved_topic = odom_topic if key == "odom" else (rgb_topic if key == "rgb" else topic)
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
            rosConnected=ros_ok, hardwareConnected=connected, temperature=self.temperature, dataState="LIVE" if connected else "OFFLINE",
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
            camera=camera, pose=data.get("tf"), imu=data.get("imu"), lidar=data.get("lidar"), wheels=data.get("encoders", []),
            map=data.get("map"), keepoutMap=data.get("keepout"), costmap=data.get("costmap"),
            socialTracks=data.get("social_paths", []),
            socialDecision=data.get("social_decision"),
            fusedObjects=data.get("fused_markers", []),
            rooms=data.get("rooms", []),
            aiAvailable="social_paths" in data or "fused_markers" in data or "social_stgcnn" in nodes_snap or "human_detector_node" in nodes_snap or "sensor_fusion_node" in nodes_snap,
            navigation=Navigation(mapping="slam_toolbox" in nodes_snap and "map" in data, localized=bool(data.get("localization")), poseAvailable="tf" in data,
                nav2=ros_ok and nav2_ready, **nav))
        errors = [RobotEvent(id=key, time=iso(wall_now), level="warning", title=f"{key}: unavailable",
                   detail=h.reason) for key, h in health.items() if not h.valid and key not in OPTIONAL_TOPICS]
        versions = {field: grid_versions[key] for key, field in GRID_FIELDS.items()
                    if key in data and grid_versions.get(key)}
        return Snapshot(source="live", timestamp=iso(wall_now), status=status, telemetry=telemetry,
            control=control_snap, sensors=health, bridge=BridgeInfo(provider="jetson_ros", connected=True, rosDomainId=domain,
            nodes=nodes_snap, diagnostics=diag), events=errors, navigationCompletions=navigation_completions,
            gridVersions=versions)
