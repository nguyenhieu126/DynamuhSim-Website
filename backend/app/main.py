import asyncio
import logging
from contextlib import asynccontextmanager
from time import perf_counter

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import SQLAlchemyError

from app.api.routes import router as api_router
from app.api.auth import router as auth_router
from app.api.admin_users import router as admin_users_router
from app.api.registration import router as registration_router
from app.api.password_reset import router as password_reset_router
from app.api.control import router as control_router
from app.api.notifications import router as notification_router
from app.api.places import router as places_router
from app.api.room_captures import router as room_capture_router
from app.services.notifications import record_room_capture
from app.services.room_captures import CaptureStore, RoomCaptureWorker
from app.services.room_recognition import SubprocessRunner
from app.services.notification_runtime import NotificationRuntime
from contextlib import suppress
from app.core.config import Settings
from app.db.database import Database, DatabaseConfigurationError
from app.services.robot import RobotService
from app.services.camera import CameraRelay
from app.services.network import NetworkProfile, POLL, SAFETY, run_in
from app.services.control import OperatorControl
from app.services.places import PlaceStore
from app.services.settings_store import SettingsStore
from app.websocket.telemetry import router as ws_router


def create_app(settings: Settings | None = None, room_runner=None) -> FastAPI:
    """``room_runner`` replaces the OCR child process (tests inject a fake engine)."""
    config = settings or Settings()
    if room_runner is not None:
        config.room_recognition_enabled = True
    database = Database(config)
    room_store = CaptureStore(config.room_capture_dir)
    robot = RobotService(config)
    control = OperatorControl(config, robot.bridge)
    network = NetworkProfile(config, robot.bridge.metrics)

    @asynccontextmanager
    async def lifespan(app):
        async def poll():
            loop = asyncio.get_running_loop()
            while True:
                started = loop.time()
                try:
                    robot.bridge.profile_name = network.name()
                    await run_in(POLL, robot.poll)
                except Exception:
                    logging.getLogger(__name__).exception("Bridge poll loop error")
                await asyncio.sleep(max(0, network.poll_interval() - (loop.time() - started)))
        async def watchdog():
            while True:
                try:
                    await run_in(SAFETY, control.expire)
                except Exception:
                    logging.getLogger(__name__).exception("Control watchdog error")
                await asyncio.sleep(.05)
        async def authority_refresh():
            while True:
                try:
                    await asyncio.to_thread(control.refresh_authority, database)
                except Exception:
                    logging.getLogger(__name__).warning("Control authority refresh unavailable; grants expire automatically.")
                await asyncio.sleep(5)  # Local sign-out and role changes revoke at once, without this poll.
        try:
            await asyncio.to_thread(database.warmup)
        except (SQLAlchemyError, DatabaseConfigurationError):
            logging.getLogger(__name__).warning("Database warmup unavailable; authentication may need to reconnect.")
        task = asyncio.create_task(poll())
        watchdog_task = asyncio.create_task(watchdog())
        authority_task = asyncio.create_task(authority_refresh())
        notifications = NotificationRuntime(database, robot, config, room_store=room_store)
        notifications.control = control
        notification_tasks = []
        if config.database_url is not None:
            notification_tasks = [
                asyncio.create_task(notifications.run_ingestion()),
                asyncio.create_task(notifications.run_email()),
            ]
        room_worker = None
        if config.room_recognition_enabled and (config.database_url is not None or room_runner is not None):
            runner = room_runner or SubprocessRunner(config.room_ocr_model_dir, config.room_ocr_device)
            room_worker = RoomCaptureWorker(
                database, config, room_store, runner,
                notifier=lambda row: record_room_capture(database, row, config.room_notification_email))
            await asyncio.to_thread(room_worker.start)
        notifications.room_worker = room_worker
        app.state.room_worker = room_worker
        try:
            yield
        finally:
            if room_worker is not None:
                await asyncio.to_thread(room_worker.stop)
            notifications.stop.set()
            task.cancel()
            watchdog_task.cancel()
            authority_task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            with suppress(asyncio.CancelledError):
                await watchdog_task
            with suppress(asyncio.CancelledError):
                await authority_task
            try:
                if control.lease:
                    await run_in(SAFETY, control.stop)
            finally:
                await asyncio.gather(*notification_tasks)
                database.dispose()

    app = FastAPI(title="PBL6 Robot Console API", version="1.1.0", lifespan=lifespan,
                  description="Demo and authenticated Jetson ROS integration. Physical movement is disabled by default.")
    app.state.database = database
    app.state.settings = config
    app.state.robot = robot
    app.state.camera_relay = CameraRelay(robot.bridge, period=network.camera_period)
    app.state.network = network
    app.state.control = control
    app.state.store = SettingsStore(config.settings_file)
    app.state.places = PlaceStore(config.places_file)
    app.state.room_store = room_store
    app.state.room_worker = None
    app.add_middleware(CORSMiddleware, allow_origins=config.cors_origins,
                       allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["Content-Type", "Authorization", "X-CSRF-Token"], allow_credentials=True)
    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError):
        if request.url.path.startswith(("/api/auth/", "/api/admin/")):
            return JSONResponse({"detail": "Invalid authentication request."}, status_code=422)
        return await request_validation_exception_handler(request, error)

    @app.middleware("http")
    async def private_api_responses(request: Request, call_next):
        started = perf_counter()
        response = await call_next(request)
        if request.url.path.startswith("/api/auth/"):
            response.headers["Server-Timing"] = f"app;dur={(perf_counter() - started) * 1000:.1f}"
        if request.url.path.startswith("/api/"):
            # Endpoints may opt into private caching (room-capture JPEGs); default is no-store.
            if "cache-control" not in response.headers or not request.url.path.startswith("/api/robot/room-captures/"):
                response.headers["Cache-Control"] = "no-store"
        return response

    app.include_router(auth_router)
    app.include_router(admin_users_router)
    app.include_router(registration_router)
    app.include_router(password_reset_router)
    app.include_router(api_router)
    app.include_router(control_router)
    app.include_router(ws_router)
    app.include_router(notification_router)
    app.include_router(places_router)
    app.include_router(room_capture_router)
    return app


app = create_app()
