"""Poll only verified bridge completions, independently of the control/watchdog loop."""
import asyncio
import logging

from app.services.notifications import process_pending, record_goal_reached

logger = logging.getLogger(__name__)


class NotificationRuntime:
    def __init__(self, database, robot, settings):
        self.database = database
        self.robot = robot
        self.settings = settings
        self.processed = set()
        self.stop = asyncio.Event()

    def ingest(self):
        if self.settings.robot_provider != "jetson_ros":
            return
        snapshot, _ = self.robot.bridge.cached()
        if snapshot.source != "live" or not snapshot.bridge.connected:
            return
        completions = snapshot.navigationCompletions
        self.processed.intersection_update(item.goalId for item in completions)
        for completion in completions:
            if completion.goalId in self.processed:
                continue
            if completion.completedAt < completion.startedAt:
                logger.warning("Navigation completion ignored due to invalid timestamps.")
            else:
                record_goal_reached(self.database, snapshot.status.robot, completion)
            self.processed.add(completion.goalId)

    async def run(self, operation, interval):
        while not self.stop.is_set():
            # Wait for the first polling interval so readiness is independent of queue I/O.
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=interval)
                return
            except asyncio.TimeoutError:
                pass
            try:
                await asyncio.to_thread(operation)
            except Exception:
                # Provider failures and schema rollout must not interrupt robot operation.
                logger.warning("Notification background operation unavailable.")

    async def run_email(self):
        await self.run(lambda: process_pending(self.database, self.settings), 2)

    async def run_ingestion(self):
        await self.run(self.ingest, 1)
