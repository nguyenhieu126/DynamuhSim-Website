from typing import Protocol

from app.schemas.robot import Snapshot


class RobotProvider(Protocol):
    """Read-only website boundary, implemented by DemoProvider/JetsonRosProvider.

    The actual ROS client lives in the native jetson_bridge package. No ROS,
    serial connection or command publisher is loaded in the website backend.
    """

    def snapshot(self) -> Snapshot: ...
