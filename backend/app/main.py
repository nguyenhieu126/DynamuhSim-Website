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
from app.core.config import Settings
from app.db.database import Database, DatabaseConfigurationError
from app.services.robot import RobotService
from app.services.settings_store import SettingsStore
from app.websocket.telemetry import router as ws_router


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings()
    database = Database(config)

    @asynccontextmanager
    async def lifespan(_app):
        try:
            try:
                await asyncio.to_thread(database.warmup)
            except (SQLAlchemyError, DatabaseConfigurationError):
                # Optional DB outages must not prevent DEMO/status service startup.
                logging.getLogger(__name__).warning("Database warmup unavailable; authentication may need to reconnect.")
            yield
        finally:
            database.dispose()

    app = FastAPI(lifespan=lifespan, title="PBL6 Robot Console API", version="1.0.0", description="Safe demo/status foundation. No physical movement or STOP endpoint is implemented.")
    app.state.database = database
    app.state.settings = config
    app.state.robot = RobotService(config)
    app.state.store = SettingsStore(config.settings_file)
    app.add_middleware(CORSMiddleware, allow_origins=config.cors_origins,
                       allow_methods=["GET", "POST", "PUT"], allow_headers=["Content-Type"], allow_credentials=True)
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
            response.headers["Cache-Control"] = "no-store"
        return response

    app.include_router(auth_router)
    app.include_router(admin_users_router)
    app.include_router(registration_router)
    app.include_router(password_reset_router)
    app.include_router(api_router)
    app.include_router(ws_router)
    return app


app = create_app()
