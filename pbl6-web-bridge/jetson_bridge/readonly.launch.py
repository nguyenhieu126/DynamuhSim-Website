"""Optional telemetry-only launch. Never starts robot bringup, Agent or Nav2."""
from pathlib import Path
from launch import LaunchDescription
from launch.actions import ExecuteProcess


def generate_launch_description():
    root = Path(__file__).resolve().parents[1]
    return LaunchDescription([
        ExecuteProcess(cmd=["bash", str(root / "jetson_bridge/start.sh"), "--readonly"],
                       cwd=str(root), output="screen")
    ])
