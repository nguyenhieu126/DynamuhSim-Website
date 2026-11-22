from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import asyncio
from contextlib import asynccontextmanager, suppress

from app.api.routes import router as api_router
from app.api.control import router as control_router
from app.core.config import Settings
from app.services.robot import RobotService
from app.services.control import OperatorControl
from app.services.settings_store import SettingsStore
from app.websocket.telemetry import router as ws_router


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings()
    robot = RobotService(config)
    control = OperatorControl(config, robot.bridge)

    @asynccontextmanager
    async def lifespan(app):
        async def poll():
            while True:
                await asyncio.to_thread(robot.poll)
                await asyncio.sleep(config.bridge_poll_interval)
        async def watchdog():
            while True:
                await asyncio.to_thread(control.expire)
                await asyncio.sleep(.05)
        task = asyncio.create_task(poll())
        watchdog_task = asyncio.create_task(watchdog())
        try:
            yield
        finally:
            task.cancel()
            watchdog_task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            with suppress(asyncio.CancelledError):
                await watchdog_task
            if control.lease:
                await asyncio.to_thread(control.stop)

    app = FastAPI(title="PBL6 Robot Console API", version="1.1.0", lifespan=lifespan,
                  description="Demo and authenticated Jetson ROS integration. Physical movement is disabled by default.")
    app.state.settings = config
    app.state.robot = robot
    app.state.control = control
    app.state.store = SettingsStore(config.settings_file)
    app.add_middleware(CORSMiddleware, allow_origins=config.cors_origins,
                       allow_methods=["GET", "PUT", "POST"], allow_headers=["Content-Type", "Authorization", "X-CSRF-Token"], allow_credentials=True)
    app.include_router(api_router)
    app.include_router(control_router)
    app.include_router(ws_router)
    return app


app = create_app()
