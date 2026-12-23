"""Offline payload/CPU benchmark for the Jetson bridge -> backend -> browser telemetry path.

No ROS, network or hardware is needed: a TelemetryCache is filled with synthetic data
sized like the real robot (school map 2120x697 @ 3 cm, keepout and global costmap of
the same extent, RPLidar C1 ~720 beams, a 300-pose Nav2 plan, a few social tracks).

Run from the repository root:
    .venv/bin/python pbl6-web-bridge/tools/bench_payload.py [--json out.json]

It prints, for the legacy full snapshot and for the versioned grid-delta snapshot
(when the code supports it): bytes/message, gzip bytes, encode/decode CPU time and
the resulting bandwidth at the configured poll / WebSocket rates.
"""
import argparse
import gzip
import json
import math
import statistics
import sys
import time
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pbl6-web-bridge"))

from jetson_bridge.telemetry import TelemetryCache, _downsample_grid  # noqa: E402
from backend.app.schemas.robot import (  # noqa: E402
    Lidar, OccupancyGrid, Pose, SocialTrack, Velocity, IMU, Wheel,
)


def stamp(now):
    return NS(sec=int(now), nanosec=int((now % 1) * 1e9))


HW_MAP = Path(__file__).resolve().parents[3] / "DynamuhSim-Hardware/ros2/dynamuhsim_navigation/maps/room.pgm"


def _base_cells():
    """Real trinary room map from the Hardware repo, tiled 5x3 (~2145x753) like the school map."""
    import numpy as np
    if HW_MAP.exists():
        raw = HW_MAP.read_bytes()
        parts = raw.split(maxsplit=4)
        w, h = int(parts[1]), int(parts[2])
        img = np.frombuffer(parts[4][: w * h], dtype=np.uint8).reshape(h, w)[::-1]
        occ = np.where(img < 100, 100, np.where(img > 250, 0, -1)).astype(np.int8)
    else:  # deterministic fallback: rooms with walls and unknown outside
        rng = np.random.default_rng(1)
        occ = np.full((251, 429), -1, np.int8)
        occ[20:230, 20:410] = 0
        occ[20, 20:410] = occ[229, 20:410] = 100
        occ[rng.integers(20, 230, 400), rng.integers(20, 410, 400)] = 100
    return np.tile(occ, (3, 5))


def grid(kind):
    import numpy as np
    occ = _base_cells()
    if kind == "keepout":
        occ = np.zeros_like(occ)
        occ[100:180, 300:700] = 100
        occ[400:450, 1200:1500] = 100
    elif kind == "costmap":
        # Inflation gradient around obstacles (values 1..99) like Nav2's inflation layer.
        walls = (occ == 100).astype(np.float32)
        try:
            import cv2
            dist = cv2.distanceTransform((1 - walls).astype(np.uint8), cv2.DIST_L2, 3)
        except ImportError:
            dist = np.where(walls > 0, 0, 10).astype(np.float32)
        infl = np.clip(99 * np.exp(-0.6 * dist), 0, 99).astype(np.int8)
        occ = np.where(occ == 100, 100, np.where(occ == -1, -1, infl)).astype(np.int8)
    h, w = occ.shape
    w2, h2, res, out = _downsample_grid(w, h, 0.03, occ.ravel())
    return OccupancyGrid(width=w2, height=h2, resolution=res, origin=Pose(x=-4.857, y=-1.717, yaw=0.0),
                         frame="map", cells=out)


def build_cache():
    now = time.time()
    frozen = time.monotonic()
    # Frozen monotonic clock: every sample stays within its TTL for the whole benchmark.
    cache = TelemetryCache(clock=lambda: frozen)
    try:
        from jetson_bridge.telemetry import _mm as rnd  # new code rounds LiDAR/plan in receive()
    except ImportError:
        rnd = float  # legacy code keeps full float precision
    cache.ros_ok = True
    cache.graph_at = cache.clock()
    cache.nav2 = True
    cache.nodes = sorted(["slam_toolbox", "bt_navigator", "controller_server", "planner_server", "amcl",
                          "collision_monitor", "velocity_smoother", "command_multiplexer", "social_stgcnn",
                          "human_detector_node", "sensor_fusion_node", "micro_ros_agent", "rplidar_node",
                          "camera", "robot_state_publisher", "ekf_filter_node", "pbl6_readonly_bridge"])
    st = stamp(now - 0.02)
    cache.store("diagnostics", {"agent_connected": "true", "motor_enabled": "true", "encoder_available": "ready",
                                "imu_initialized": "true", "transport": "serial", "applied_pwm_FL": "0",
                                "applied_pwm_FR": "0", "applied_pwm_RL": "0", "applied_pwm_RR": "0"}, None, False)
    cache.store("imu", IMU(acceleration=(0.0123456789, -0.0234567891, 9.8123456789),
                           angular=(0.00123456, -0.00234567, 0.0123456), orientation=None), st)
    cache.store("encoders", [Wheel(wheel=w, rpm=12.345678, velocity=0.0401234, angularVelocity=1.29384756,
                                   position=123.456789) for w in ("FL", "FR", "RL", "RR")], st)
    ranges = [0.15 + 5 * abs(math.sin(i * 0.0137)) + 1e-7 * i for i in range(720)]
    ranges = [None if i % 37 == 0 else rnd(r) for i, r in enumerate(ranges)]
    cache.store("lidar", Lidar(ranges=ranges, min=0.05, max=12.0, rate=10.0, nearest=0.15, angleMin=-math.pi,
                               angleIncrement=2 * math.pi / 720, frame="laser"), st)
    cache.store("odom", (Velocity(vx=0.1234567, vy=0.0, wz=0.0345678), Pose(x=1.23456789, y=2.3456789, yaw=12.3456789)), st)
    cache.store("map", grid("map"), st)
    cache.store("keepout", grid("keepout"), None, False)
    cache.store("costmap", grid("costmap"), None, False)
    cache.store("tf", Pose(x=1.23456789, y=2.3456789, yaw=12.3456789), st)
    cache.store("localization", True, st)
    yaw = (lambda v: round(v, 2)) if rnd is not float else float
    cache.store("path", [Pose(x=rnd(1 + i * 0.0312345), y=rnd(2 + math.sin(i / 30) * 0.5), yaw=yaw(10.123456 + i * 0.01))
                         for i in range(300)], st)
    cache.store("navigation", {"status": "Executing", "activeGoalId": "ab" * 16, "cancellation": "Not confirmed"}, None, False)
    cache.store("feedback", {"distanceRemaining": 4.123456789, "navigationTime": 12.3456789}, None, False)
    cache.store("social_paths", [SocialTrack(id=i, position=(1.0 + i, 2.0), history=[(1.0 + k * 0.1, 2.0) for k in range(8)],
                                             predicted=[(1.0 + k * 0.1, 2.1) for k in range(12)]) for i in range(4)], None, False)
    for key in cache.samples:
        cache.discovery[key] = ""
    return cache


def timed(fn, repeat):
    samples = []
    result = None
    for _ in range(repeat):
        t0 = time.perf_counter()
        result = fn()
        samples.append((time.perf_counter() - t0) * 1000)
    return result, statistics.median(samples)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=15)
    parser.add_argument("--poll-hz", type=float, default=2.5, help="backend /snapshot poll rate (0.40 s in .env)")
    parser.add_argument("--ws-hz", type=float, default=2.0, help="telemetry WebSocket frame rate per browser")
    parser.add_argument("--json", help="write results here")
    args = parser.parse_args()
    cache = build_cache()
    results = {}

    def legacy():
        data = cache.snapshot().model_dump(mode="json")
        return json.dumps(data, separators=(",", ":")).encode()

    payload, ms_build = timed(legacy, args.repeat)
    packed, ms_gzip = timed(lambda: gzip.compress(payload, compresslevel=1), args.repeat)
    results["legacy_full"] = {
        "json_bytes": len(payload), "gzip_bytes": len(packed),
        "bridge_build_dump_ms_p50": round(ms_build, 2), "bridge_gzip_ms_p50": round(ms_gzip, 2),
    }
    # Backend side: validation + per-browser frame (deep copy + dump + json).
    from backend.app.schemas.robot import Snapshot
    snap, ms_validate = timed(lambda: Snapshot.model_validate(json.loads(payload)), args.repeat)
    frame, ms_frame = timed(lambda: json.dumps(snap.model_copy(deep=True).model_dump(mode="json")).encode(), args.repeat)
    results["legacy_full"].update(backend_validate_ms_p50=round(ms_validate, 2), backend_ws_frame_ms_p50=round(ms_frame, 2),
                                  ws_frame_bytes=len(frame))

    delta = getattr(cache, "grid_versions", None) is not None
    if delta:
        from jetson_bridge.service import serialize_snapshot
        versions = cache.snapshot().gridVersions or {}

        def steady():
            return serialize_snapshot(cache, have=versions, compact=True)

        body, ms_delta = timed(steady, args.repeat)
        packed_d, ms_gzip_d = timed(lambda: gzip.compress(body, compresslevel=1), args.repeat)
        results["delta_steady"] = {
            "json_bytes": len(body), "gzip_bytes": len(packed_d),
            "bridge_build_dump_ms_p50": round(ms_delta, 2), "bridge_gzip_ms_p50": round(ms_gzip_d, 2),
        }
        full_c = serialize_snapshot(cache, have={}, compact=True)
        results["delta_first_full"] = {"json_bytes": len(full_c), "gzip_bytes": len(gzip.compress(full_c, compresslevel=1))}
        # Backend side with the real provider + WebSocket encoder (needs the PC backend on sys.path).
        backend_dir = ROOT / "backend"
        if backend_dir.exists():
            sys.path.insert(0, str(backend_dir))
            from app.core.config import Settings
            from app.services.providers import JetsonRosProvider
            from app.websocket.telemetry import encode_frame
            provider = JetsonRosProvider(Settings(_env_file=None, robot_provider="jetson_ros", jetson_bridge_token="t" * 32))
            frames = [json.loads(full_c)]
            provider.request = lambda *a, **k: frames[0]
            provider.poll()
            frames[0] = json.loads(body)
            _, ms_poll = timed(lambda: (setattr(provider, "next_attempt", 0.), provider.poll()), args.repeat)
            sent = {}
            first_frame = encode_frame(provider.snapshot(), sent)
            ws_steady, ms_ws = timed(lambda: encode_frame(provider.snapshot(), sent), args.repeat)
            results["delta_steady"].update(
                backend_poll_validate_merge_ms_p50=round(ms_poll, 2), backend_ws_frame_ms_p50=round(ms_ws, 2),
                ws_frame_bytes=len(ws_steady.encode()), ws_first_frame_bytes=len(first_frame.encode()))

    for name, row in results.items():
        if "gzip_bytes" in row and name != "delta_first_full":
            row["link_kbit_s_at_poll_rate"] = round(row["gzip_bytes"] * 8 * args.poll_hz / 1000, 1)
    print(json.dumps(results, indent=2))
    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
