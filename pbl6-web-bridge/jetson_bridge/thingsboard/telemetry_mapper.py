"""Flatten the shared, freshness-filtered snapshot into ThingsBoard values."""

import base64
import json
import math
from pathlib import Path

from backend.app.schemas.robot import Snapshot


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def map_snapshot(snapshot: Snapshot) -> dict:
    """Omit unavailable numeric measurements and always report connection status."""
    def fresh(key):
        health = snapshot.sensors.get(key)
        return bool(snapshot.status.rosConnected and health and health.valid and health.state == "LIVE")

    def record(key, value):
        if _finite(value):
            mapped[key] = value

    telemetry = snapshot.telemetry
    esp32 = fresh("diagnostics") and snapshot.status.hardwareConnected
    imu = telemetry.imu if telemetry and fresh("imu") else None
    wheels = telemetry.wheels if telemetry and fresh("encoders") else []
    lidar = telemetry.lidar if telemetry and fresh("lidar") else None
    wheel_values = {wheel.wheel: wheel.rpm for wheel in wheels if _finite(wheel.rpm)}
    camera = telemetry.camera if telemetry else None
    mapped = {
        "data_source": snapshot.source,
        "robot_online": esp32,
        "ros_connected": snapshot.status.rosConnected,
        "esp32_connected": esp32,
        "imu_connected": imu is not None,
        "encoder_connected": set(wheel_values) == {"FL", "FR", "RL", "RR"},
        "lidar_connected": lidar is not None,
        "camera_connected": bool(camera and camera.rgb and fresh("rgb")),
        "depth_connected": bool(camera and camera.depth and fresh("depth")),
    }

    for wheel, rpm in wheel_values.items():
        record(f"rpm_{wheel.lower()}", rpm)
    if imu and imu.orientation is not None:
        for axis, orientation in zip(("roll", "pitch", "yaw"), imu.orientation):
            record(f"imu_{axis}", orientation)
    if telemetry and fresh("odom"):
        if telemetry.velocity:
            vx, vy, wz = telemetry.velocity.vx, telemetry.velocity.vy, telemetry.velocity.wz
            record("linear_vx", vx)
            record("linear_vy", vy)
            record("angular_wz", wz)
            if _finite(vx) and _finite(vy):
                record("actual_speed", math.hypot(vx, vy))
        if telemetry.odomPose:
            record("pose_x", telemetry.odomPose.x)
            record("pose_y", telemetry.odomPose.y)
    if lidar:
        record("obstacle_distance", lidar.nearest)
    return mapped


def _compact_jpeg_data_url(jpeg_bytes, max_width=320, max_height=240, max_b64_bytes=22000):
    """Shrink an already-encoded JPEG preview for bounded ThingsBoard MQTT telemetry."""
    if not jpeg_bytes:
        return None
    raw = jpeg_bytes
    try:
        import cv2
        import numpy as np

        buf = np.frombuffer(jpeg_bytes, dtype=np.uint8)
        img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
        if img is None:
            return None
        h, w = img.shape[:2]
        ratio = min(1.0, max_width / max(1, w), max_height / max(1, h))
        if ratio < 1.0:
            img = cv2.resize(img, (max(1, round(w * ratio)), max(1, round(h * ratio))), interpolation=cv2.INTER_AREA)
        for quality in (48, 35, 25):
            ok, encoded = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
            if not ok:
                return None
            candidate = encoded.tobytes()
            if ((len(candidate) + 2) // 3) * 4 <= max_b64_bytes:
                raw = candidate
                break
        else:
            return None
    except Exception:
        if ((len(raw) + 2) // 3) * 4 > max_b64_bytes:
            return None
    return "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")


def map_lidar_scan(snapshot: Snapshot, max_points=90, max_range_m=5.0):
    """Downsample fresh 2D LaserScan into compact JSON [[x,y],...] in metres."""
    health = snapshot.sensors.get("lidar")
    if not (snapshot.status.rosConnected and health and health.valid and health.state == "LIVE"):
        return None
    lidar = snapshot.telemetry.lidar if snapshot.telemetry else None
    if (lidar is None or not lidar.ranges
            or lidar.angleMin is None or lidar.angleIncrement is None):
        return None
    n = len(lidar.ranges)
    step = max(1, n // max_points)
    r_min = lidar.min if _finite(lidar.min) else 0.05
    r_max = min(max_range_m, lidar.max) if _finite(lidar.max) else max_range_m
    points = []
    for i in range(0, n, step):
        r = lidar.ranges[i]
        if r is not None and _finite(r) and r_min <= r <= r_max:
            angle = lidar.angleMin + i * lidar.angleIncrement
            points.append([round(r * math.cos(angle), 2), round(r * math.sin(angle), 2)])
            if len(points) >= max_points:
                break
    return json.dumps(points, separators=(",", ":"))


def map_media(snapshot: Snapshot, frames=None) -> dict:
    """Build bounded camera JPEG data-URLs and 2D LiDAR points for ThingsBoard widgets."""
    out = {}
    scan_json = map_lidar_scan(snapshot)
    if scan_json is not None:
        out["lidar_scan"] = scan_json
    if frames is not None and snapshot.status.rosConnected:
        read = getattr(frames, "read_wait", frames.read)
        for channel, key in (("rgb", "camera_rgb_frame"), ("depth", "camera_depth_frame")):
            health = snapshot.sensors.get(channel)
            if health and health.valid and health.state == "LIVE":
                url = _compact_jpeg_data_url(read(channel))
                if url:
                    out[key] = url
    return out


class SystemMetrics:
    """Read local Linux CPU/RAM and CPU thermal zones without additional packages.

    CPU usage is calculated over consecutive reads. The first sample only sets
    the baseline. Missing, invalid or inaccessible system metrics are omitted.
    """

    def __init__(self, proc=Path("/proc"), thermal=Path("/sys/class/thermal")):
        self.proc = Path(proc)
        self.thermal = Path(thermal)
        self.previous_cpu = None

    def _cpu(self):
        try:
            fields = (self.proc / "stat").read_text().splitlines()[0].split()
            ticks = [int(value) for value in fields[1:9]]
            if fields[0] != "cpu" or len(ticks) != 8 or any(value < 0 for value in ticks):
                raise ValueError("Invalid CPU counters")
            current = (sum(ticks), ticks[3] + ticks[4])
            previous, self.previous_cpu = self.previous_cpu, current
            if previous:
                elapsed = current[0] - previous[0]
                idle = current[1] - previous[1]
                if elapsed > 0 and 0 <= idle <= elapsed:
                    return 100 * (elapsed - idle) / elapsed
        except (OSError, ValueError, IndexError):
            self.previous_cpu = None
        return None

    def _ram(self):
        try:
            values = {}
            for line in (self.proc / "meminfo").read_text().splitlines():
                key, _, value = line.partition(":")
                if key in ("MemTotal", "MemAvailable"):
                    values[key] = int(value.split()[0])
            total, available = values["MemTotal"], values["MemAvailable"]
            if total > 0 and 0 <= available <= total:
                return 100 * (total - available) / total
        except (OSError, KeyError, ValueError, IndexError):
            pass
        return None

    def _temperature(self):
        readings = []
        for zone in self.thermal.glob("thermal_zone*"):
            try:
                # Jetson exposes CPU-therm/cpu-thermal zones. A GPU/board sensor
                # is a different measurement, so it is never used as a fallback.
                if "cpu" not in (zone / "type").read_text().strip().lower():
                    continue
                temperature = float((zone / "temp").read_text()) / 1000.0
                if _finite(temperature) and temperature > -273.15:
                    readings.append(temperature)
            except (OSError, ValueError):
                continue
        return max(readings, default=None)

    def read(self):
        readings = {
            "jetson_cpu": self._cpu(),
            "jetson_ram": self._ram(),
            "jetson_temperature": self._temperature(),
        }
        return {key: value for key, value in readings.items() if _finite(value)}


_system_metrics = SystemMetrics()


def read_system_metrics():
    """Sample metrics from the host running the LIVE bridge."""
    return _system_metrics.read()
