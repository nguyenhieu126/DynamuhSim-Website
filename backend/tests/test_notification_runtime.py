from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.schemas.robot import BridgeInfo, NavigationCompletion, Pose, RobotStatus, Snapshot
from app.services.notification_runtime import NotificationRuntime


def test_ingestion_accepts_authenticated_live_cache_only_and_deduplicates():
    now = datetime.now(timezone.utc)
    completion = NavigationCompletion(goalId="a" * 32, startedAt=now, completedAt=now,
                                      goal=Pose(x=1, y=2, yaw=3))
    snapshot = Snapshot(source="demo", timestamp=now.isoformat(),
                        status=RobotStatus(state="DEMO", robot="test-robot"),
                        navigationCompletions=[completion],
                        bridge=BridgeInfo(connected=True))
    bridge = Mock()
    bridge.cached.return_value = (snapshot, 0)
    settings = SimpleNamespace(robot_provider="jetson_ros")
    database = Mock()
    runtime = NotificationRuntime(database, SimpleNamespace(bridge=bridge), settings)
    with patch("app.services.notification_runtime.record_goal_reached") as record:
        runtime.ingest()
        record.assert_not_called()
        snapshot.source = "live"
        snapshot.bridge.connected = False
        runtime.ingest()
        record.assert_not_called()
        snapshot.bridge.connected = True
        settings.robot_provider = "demo"
        runtime.ingest()
        record.assert_not_called()
        settings.robot_provider = "jetson_ros"
        malformed = completion.model_copy(update={"goalId": "b" * 32, "completedAt": now - timedelta(seconds=1)})
        snapshot.navigationCompletions.insert(0, malformed)
        runtime.ingest()
        runtime.ingest()
        record.assert_called_once_with(database, "test-robot", completion)
