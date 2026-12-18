import json
import math

import pytest

from backend.app.schemas.robot import (
    Camera, IMU, Lidar, Pose, RobotStatus, SensorHealth, Snapshot, Telemetry,
    Velocity, Wheel,
)
from jetson_bridge.telemetry import TelemetryCache


def make_snapshot(source="live"):
    return Snapshot(
        source=source, timestamp="2026-12-18T00:00:00Z",
        status=RobotStatus(state="STOPPED", robot="PBL6-01",
                           hardwareConnected=True, rosConnected=True),
        sensors={key: SensorHealth(valid=True, available=True, state="LIVE")
                 for key in ("diagnostics", "imu", "encoders", "odom", "lidar", "rgb", "depth")},
        telemetry=Telemetry(
            wheels=[Wheel(wheel=wheel, rpm=rpm, velocity=0)
                    for wheel, rpm in zip(("RR", "FL", "RL", "FR"), (4, -1, 3, -2))],
            imu=IMU(acceleration=(0, 0, 9.81), angular=(0, 0, 0),
                    orientation=(1, -2, 3)),
            velocity=Velocity(vx=0.3, vy=-0.4, wz=-0.7),
            odomPose=Pose(x=1.2, y=-3.4, yaw=5),
            pose=Pose(x=10, y=20, yaw=0),
            lidar=Lidar(ranges=[1, 2], min=0.1, max=10, nearest=1),
            camera=Camera(rgb=True, depth=True),
        ),
    )


@pytest.mark.parametrize("source", ["live", "demo"])
def test_maps_shared_snapshot_with_signed_rpm_and_existing_units(source):
    from jetson_bridge.thingsboard.telemetry_mapper import map_snapshot

    mapped = map_snapshot(make_snapshot(source))
    assert mapped == {
        "data_source": source, "robot_online": True, "ros_connected": True,
        "esp32_connected": True, "imu_connected": True, "encoder_connected": True,
        "lidar_connected": True, "camera_connected": True, "depth_connected": True,
        "rpm_fl": -1, "rpm_fr": -2, "rpm_rl": 3, "rpm_rr": 4,
        "imu_roll": 1, "imu_pitch": -2, "imu_yaw": 3,
        "linear_vx": 0.3, "linear_vy": -0.4, "angular_wz": -0.7,
        "pose_x": 1.2, "pose_y": -3.4, "obstacle_distance": 1,
        "actual_speed": 0.5,
    }


def test_omits_missing_values_and_disables_stale_hardware_flags():
    from jetson_bridge.thingsboard.telemetry_mapper import map_snapshot

    snapshot = make_snapshot()
    snapshot.sensors["imu"].valid = False
    snapshot.sensors["encoders"].state = "STALE"
    snapshot.sensors["rgb"].valid = False
    snapshot.sensors["diagnostics"].valid = False
    snapshot.telemetry.lidar.nearest = None
    snapshot.telemetry.velocity = None
    mapped = map_snapshot(snapshot)
    for key in ("imu_connected", "encoder_connected", "camera_connected",
                "esp32_connected", "robot_online"):
        assert mapped[key] is False
    assert mapped["ros_connected"]
    assert mapped["depth_connected"]
    assert mapped["lidar_connected"]
    assert not {"rpm_fl", "imu_roll", "obstacle_distance", "linear_vx",
                "actual_speed"} & mapped.keys()


def test_nonfinite_live_values_are_never_serialized():
    from jetson_bridge.thingsboard.telemetry_mapper import map_snapshot

    snapshot = make_snapshot()
    snapshot.telemetry.velocity.vx = math.inf
    snapshot.telemetry.imu.orientation = (math.nan, 2, 3)
    snapshot.telemetry.wheels[0].rpm = math.nan
    snapshot.telemetry.odomPose.x = math.nan
    snapshot.telemetry.lidar.nearest = math.inf
    mapped = map_snapshot(snapshot)
    assert not {"linear_vx", "imu_roll", "rpm_rr", "pose_x",
                "obstacle_distance", "actual_speed"} & mapped.keys()
    assert mapped["linear_vy"] == -0.4
    json.dumps(mapped, allow_nan=False)


def test_snapshot_without_ros_health_never_fabricates_measurement():
    from jetson_bridge.thingsboard.telemetry_mapper import map_snapshot

    result = map_snapshot(TelemetryCache().snapshot())
    assert result["data_source"] == "live"
    assert not any(v for k, v in result.items() if k != "data_source")
    assert len(result) == 9


def test_imu_orientation_unavailable_and_odometry_pose_does_not_use_map_pose():
    from jetson_bridge.thingsboard.telemetry_mapper import map_snapshot

    snapshot = make_snapshot()
    snapshot.telemetry.imu.orientation = None
    snapshot.telemetry.odomPose = None
    mapped = map_snapshot(snapshot)
    assert mapped["imu_connected"]
    assert not {"imu_roll", "imu_pitch", "imu_yaw", "pose_x", "pose_y"} & mapped.keys()


def test_system_metrics_use_cpu_delta_ram_available_and_cpu_thermal_only(tmp_path):
    from jetson_bridge.thingsboard.telemetry_mapper import SystemMetrics

    proc = tmp_path / "proc"
    thermal = tmp_path / "thermal"
    proc.mkdir()
    thermal.mkdir()
    (proc / "stat").write_text("cpu 10 0 10 80 0 0 0 0 0 0\n")
    (proc / "meminfo").write_text("MemTotal: 1000 kB\nMemAvailable: 250 kB\n")
    for index, kind, temperature in [(0, "gpu-therm", "90000"), (1, "cpu-therm", "42000")]:
        zone = thermal / f"thermal_zone{index}"
        zone.mkdir()
        (zone / "type").write_text(kind)
        (zone / "temp").write_text(temperature)
    system = SystemMetrics(proc=proc, thermal=thermal)
    assert system.read() == {"jetson_ram": 75.0, "jetson_temperature": 42.0}
    (proc / "stat").write_text("cpu 20 0 20 100 0 0 0 0 0 0\n")
    assert system.read() == {"jetson_cpu": 50.0, "jetson_ram": 75.0,
                             "jetson_temperature": 42.0}


def test_unavailable_or_invalid_system_metrics_are_omitted(tmp_path):
    from jetson_bridge.thingsboard.telemetry_mapper import SystemMetrics

    assert SystemMetrics(proc=tmp_path, thermal=tmp_path).read() == {}
    (tmp_path / "stat").write_text("cpu 1 -1 2 3\n")
    (tmp_path / "meminfo").write_text("MemTotal: 1000 kB\nMemAvailable: 2000 kB\n")
    zone = tmp_path / "thermal_zone0"
    zone.mkdir()
    (zone / "type").write_text("cpu-therm")
    (zone / "temp").write_text("nan")
    assert SystemMetrics(proc=tmp_path, thermal=tmp_path).read() == {}
