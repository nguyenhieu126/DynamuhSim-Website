"""Optional telemetry-only launch. Never starts robot bringup, Agent or Nav2."""
from pathlib import Path
from launch import LaunchDescription
from launch.actions import ExecuteProcess, SetEnvironmentVariable


def generate_launch_description():
    python = Path(__file__).resolve().parents[1] / "venv/bin/python"
    return LaunchDescription([SetEnvironmentVariable("PBL6_ENABLE_LIVE_CONTROL", "false"), SetEnvironmentVariable("PBL6_ENABLE_NAVIGATION", "false"), ExecuteProcess(cmd=[str(python), "-m", "jetson_bridge.service"], output="screen")])
