"""Poll only verified bridge completions, independently of the control/watchdog loop."""
import asyncio
from datetime import datetime, timezone
import logging

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.db.models import RoomCapture
from app.services.notifications import changes, process_pending, record_goal_failed, record_goal_reached
from app.services.room_captures import InvalidImage, inspect_jpeg, utc_now
from app.services.verification_mail import warm_notification_channel

logger = logging.getLogger(__name__)


# New events wake the email worker at once; polling only picks up scheduled retries.
EMAIL_POLL_S = 15
EMAIL_BATCH = 10


class NotificationRuntime:
    def __init__(self, database, robot, settings, room_store=None, room_worker=None):
        self.database = database
        self.robot = robot
        self.settings = settings
        self.room_store = room_store
        self.room_worker = room_worker
        self.control = None  # set by the app; knows which goals were stops on a route
        self.processed = set()
        self.stop = asyncio.Event()
        self.wake = asyncio.Event()

    def _capture_final_photo(self, snapshot, completion):
        """Grab the latest Jetson RGB (with YOLO BBox) frame on goal SUCCEEDED or ABORTED."""
        if self.room_store is None or not getattr(self.settings, "room_recognition_enabled", False):
            return
        is_success = getattr(completion, "status", "SUCCEEDED") == "SUCCEEDED"
        capture_id = completion.goalId if is_success else f"manual-{completion.goalId}"
        trigger = "nav_goal_succeeded" if is_success else "manual"
        goal_id = completion.goalId if is_success else None
        expected_room = None if is_success else "GOAL_FAILED"
        try:
            with self.database.session() as session:
                if session.scalar(select(RoomCapture.id).where(RoomCapture.id == capture_id).limit(1)):
                    return
            jpeg = self.robot.bridge.request("/camera/rgb", binary=True)
            if not jpeg or len(jpeg) > self.settings.room_capture_max_bytes:
                return
            width, height = inspect_jpeg(jpeg, self.settings.room_capture_max_pixels_side)
            image_name = self.room_store.write_image(capture_id, jpeg)
            end = completion.completedAt
            if isinstance(end, str):
                end = datetime.fromisoformat(end)
            if end.tzinfo is None:
                end = end.replace(tzinfo=timezone.utc)
            pose_obj = snapshot.telemetry.pose if snapshot.telemetry else None
            pose = {"frame_id": "map", "x": pose_obj.x, "y": pose_obj.y, "yaw": pose_obj.yaw} if pose_obj else None
            with self.database.session() as session:
                session.add(RoomCapture(
                    id=capture_id, goal_id=goal_id, trigger=trigger,
                    robot_name=snapshot.status.robot, captured_at=end,
                    goal_succeeded_at=end if is_success else None,
                    received_at=utc_now(), robot_pose=pose,
                    map_name=None, expected_room=expected_room,
                    expected_room_distance_m=None,
                    image_path=image_name, image_width=width, image_height=height,
                    image_bytes=len(jpeg), status="queued",
                ))
                session.commit()
            if self.room_worker is not None:
                self.room_worker.submit(capture_id)
        except (InvalidImage, IntegrityError, SQLAlchemyError, OSError, ValueError) as exc:
            logger.warning("Final goal photo capture skipped for %s: %s", capture_id[:16], type(exc).__name__)
        except Exception as exc:
            logger.warning("Final goal photo capture unavailable for %s: %s", capture_id[:16], type(exc).__name__)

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
                status = getattr(completion, "status", "SUCCEEDED")
                waypoint = self.control is not None and self.control.take_waypoint(completion.goal)
                if status == "SUCCEEDED" and waypoint:
                    pass  # The route page shows progress; one message at the end is enough.
                elif status == "SUCCEEDED":
                    record_goal_reached(self.database, snapshot.status.robot, completion)
                    self._capture_final_photo(snapshot, completion)
                elif status == "ABORTED":
                    record_goal_failed(self.database, snapshot.status.robot, completion)
                    self._capture_final_photo(snapshot, completion)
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

    async def pause(self, timeout):
        """Wait for new work, shutdown or the timeout. True means shut down."""
        waiters = [asyncio.create_task(self.stop.wait()), asyncio.create_task(self.wake.wait())]
        await asyncio.wait(waiters, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        for waiter in waiters:
            waiter.cancel()
        await asyncio.gather(*waiters, return_exceptions=True)
        return self.stop.is_set()

    async def run_email(self):
        loop = asyncio.get_running_loop()
        def notify():  # Events are recorded on worker threads.
            try:
                loop.call_soon_threadsafe(self.wake.set)
            except RuntimeError:
                pass  # The loop closed during shutdown.
        changes.email_listeners.add(notify)
        try:
            delay = 2  # Readiness must not depend on queue I/O.
            while not await self.pause(delay):
                woken = self.wake.is_set()
                self.wake.clear()
                delay = EMAIL_POLL_S
                warming = asyncio.create_task(asyncio.to_thread(
                    warm_notification_channel, self.settings)) if woken else None
                try:
                    while not self.stop.is_set() and await asyncio.to_thread(
                            process_pending, self.database, self.settings, EMAIL_BATCH) == EMAIL_BATCH:
                        pass  # A full batch means more jobs are waiting.
                except Exception:
                    logger.warning("Notification background operation unavailable.")
                if warming is not None:
                    await warming
        finally:
            changes.email_listeners.discard(notify)

    async def run_ingestion(self):
        await self.run(self.ingest, 1)
