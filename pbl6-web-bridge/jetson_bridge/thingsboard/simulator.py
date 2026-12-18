"""DEMO-only deterministic Mecanum kinematics; no ROS or hardware dependency."""
import math
import time
from datetime import datetime, timezone
from threading import RLock

from backend.app.schemas.robot import (
    BridgeInfo, Camera, ControlStatus, IMU, Lidar, Navigation, Pose,
    RobotStatus, SensorHealth, Snapshot, Telemetry, Velocity, Wheel,
)
from .rpc_handler import DIRECTIONS, RpcHandler


class Simulator:
    # Independent demonstration geometry and speed settings.
    WHEEL_RADIUS = .031
    LEVER_ARM = .20

    def __init__(self, clock=time.monotonic, wall=time.time, rpc_enabled=True):
        self.clock, self.wall = clock, wall
        self.lock = RLock()
        self.rpc_enabled = rpc_enabled
        self.linear_speed = .30
        self.angular_speed = .60
        self.mode = "manual"
        self.command_status = "stopped"
        self.direction = None
        self.deadline = None
        self.last_update = clock()
        self.x = self.y = self.yaw = 0.0
        self.wheel_positions = [0.0] * 4

    def _velocity(self):
        direction = DIRECTIONS.get(self.direction, (0, 0, 0))
        return (
            direction[0] * self.linear_speed,
            direction[1] * self.linear_speed,
            direction[2] * self.angular_speed,
        )

    def _wheel_angular(self, vx, vy, wz):
        turn = self.LEVER_ARM * wz
        return tuple(value / self.WHEEL_RADIUS for value in (
            vx - vy - turn, vx + vy + turn, vx + vy - turn, vx - vy + turn
        ))

    def _advance(self):
        now = self.clock()
        end = min(now, self.deadline) if self.deadline is not None else now
        dt = max(0., end - self.last_update)
        vx, vy, wz = self._velocity()
        # Commands are single-axis, so translation has constant heading over dt.
        self.x += (math.cos(self.yaw) * vx - math.sin(self.yaw) * vy) * dt
        self.y += (math.sin(self.yaw) * vx + math.cos(self.yaw) * vy) * dt
        self.yaw = (self.yaw + wz * dt + math.pi) % (2 * math.pi) - math.pi
        for index, angular in enumerate(self._wheel_angular(vx, vy, wz)):
            self.wheel_positions[index] += angular * dt
        self.last_update = now
        if self.deadline is not None and now >= self.deadline:
            self._stop("command_timeout")

    def _stop(self, reason):
        self.direction = None
        self.deadline = None
        self.command_status = reason

    def stop(self, reason="stopped"):
        with self.lock:
            self._advance()
            self._stop(reason)

    def set_speed(self, speed, *, angular=False):
        with self.lock:
            self._advance()
            if angular:
                self.angular_speed = speed
            else:
                self.linear_speed = speed
            if not any(self._velocity()):
                self._stop("stopped")

    def set_mode(self, mode):
        with self.lock:
            self._advance()
            self._stop("mode_changed")
            self.mode = mode

    def move(self, direction, lease):
        with self.lock:
            self._advance()
            if not self.rpc_enabled or self.mode != "manual":
                raise PermissionError("Manual DEMO control required")
            self.direction = direction
            if not any(self._velocity()):
                self._stop("stopped")
                return
            self.deadline = self.clock() + lease
            self.command_status = "moving"

    def control_state(self):
        with self.lock:
            self._advance()
            return {
                "target_linear_speed": self.linear_speed,
                "target_angular_speed": self.angular_speed,
                "control_mode": self.mode,
                "control_enabled": self.rpc_enabled,
                "command_status": self.command_status,
                "active_control_source": "thingsboard_demo" if self.direction else "none",
            }

    def snapshot(self):
        with self.lock:
            self._advance()
            timestamp = datetime.fromtimestamp(self.wall(), timezone.utc).isoformat()
            vx, vy, wz = self._velocity()
            yaw = math.degrees(self.yaw)
            moving = any((vx, vy, wz))
            wheels = [
                Wheel(wheel=label, rpm=angular * 60 / (2 * math.pi),
                      velocity=angular * self.WHEEL_RADIUS, angularVelocity=angular,
                      position=position)
                for label, angular, position in zip(
                    ("FL", "FR", "RL", "RR"), self._wheel_angular(vx, vy, wz),
                    self.wheel_positions,
                )
            ]
            sensors = {
                key: SensorHealth(available=True, valid=True, state="LIVE",
                                  updatedAt=timestamp, ageMs=0, reason="Simulated")
                for key in ("diagnostics", "imu", "encoders", "lidar", "odom", "rgb", "depth")
            }
            # Planar demonstration with a single stationary obstacle at x=3 m, y=0.
            nearest = max(.05, min(6., math.hypot(3 - self.x, self.y)))
            return Snapshot(
                source="demo", timestamp=timestamp,
                status=RobotStatus(state="DEMO", robot="DynamuhSim-DEMO",
                                   rosConnected=True, hardwareConnected=True,
                                   moving=moving, dataState="DEMO"),
                sensors=sensors,
                bridge=BridgeInfo(provider="demo", connected=True, diagnostics={
                    "agent_connected": "true", "encoder_available": "ready",
                    "imu_initialized": "true",
                }),
                telemetry=Telemetry(
                    velocity=Velocity(vx=vx, vy=vy, wz=wz),
                    odomPose=Pose(x=self.x, y=self.y, yaw=yaw),
                    imu=IMU(acceleration=(0, 0, 9.81), angular=(0, 0, wz),
                            orientation=(0, 0, yaw)),
                    wheels=wheels,
                    lidar=Lidar(ranges=[nearest], min=.05, max=6., nearest=nearest),
                    camera=Camera(rgb=True, depth=True),
                    navigation=Navigation(status="Simulated auto mode" if self.mode == "auto"
                                          else "Manual demo"),
                ),
                control=ControlStatus(enabled=self.rpc_enabled, ready=self.rpc_enabled,
                                      state=self.mode.upper(),
                                      limits=(1., 1., 1.2), reason=self.command_status),
            )

    def system_metrics(self):
        with self.lock:
            self._advance()
            moving = any(self._velocity())
            return {
                "jetson_cpu": 25.0 if moving else 12.0,
                "jetson_ram": 38.0,
                "jetson_temperature": 48.0 if moving else 42.0,
            }


def main():
    from .config import Config
    from .publisher import Adapter

    config = Config.from_env()
    if not config.enabled or config.mode != "demo":
        raise SystemExit("Simulator requires PBL6_THINGSBOARD_ENABLED=true and MODE=demo")
    try:
        import paho.mqtt.client  # Ensure CLI dependencies are available before starting.
    except ImportError:
        raise SystemExit("Install paho-mqtt in the deployment Python environment first") from None
    simulator = Simulator(rpc_enabled=config.rpc_enabled)
    handler = RpcHandler(simulator, enabled=config.rpc_enabled)
    adapter = Adapter(config, snapshot=simulator.snapshot, rpc=handler,
                      system_metrics=simulator.system_metrics,
                      control_state=handler.control_state)
    try:
        adapter.start()
        print("ThingsBoard DEMO simulator running. Ctrl+C to stop.", flush=True)
        while True:
            time.sleep(.25)
    except KeyboardInterrupt:
        pass
    finally:
        handler.disconnect()
        adapter.stop()


if __name__ == "__main__":
    main()
