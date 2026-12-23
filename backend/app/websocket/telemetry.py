import asyncio
import json
import time

from anyio import CancelScope
from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect, WebSocketException

from starlette.concurrency import run_in_threadpool
from app.api.auth import require_user
from app.api.notifications import notification_page
from app.db.database import DatabaseConfigurationError
from sqlalchemy.exc import SQLAlchemyError
from app.services.camera import FRAME_PERIOD

router = APIRouter()
GRID_FIELDS = ("map", "keepoutMap", "costmap")


def encode_frame(snapshot, sent_versions, notifications=None):
    """JSON text for one telemetry frame; grids this socket already holds are left out.

    `gridVersions` always names every grid present, so the browser can tell "unchanged, reuse
    your copy" (version listed, grid missing) from "unavailable" (version absent, grid missing).
    """
    versions = snapshot.gridVersions or {}
    t = snapshot.telemetry
    skip = {}
    if t is not None:
        for field in GRID_FIELDS:
            version = versions.get(field)
            if getattr(t, field) is None or not version:
                sent_versions.pop(field, None)
            elif sent_versions.get(field) == version:
                skip[field] = True
            else:
                sent_versions[field] = version
    frame = snapshot.model_dump(mode="json", exclude={"telemetry": skip} if skip else None)
    if notifications is not None:
        frame["notifications"] = notifications
    return json.dumps(frame, separators=(",", ":"), ensure_ascii=False)


@router.websocket("/ws/telemetry")
async def telemetry_socket(websocket: WebSocket, _user=Depends(require_user)):
    origin = websocket.headers.get("origin")
    if origin not in websocket.app.state.settings.cors_origins:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    checked = time.monotonic()
    last_notification_poll = 0.0
    pending = None
    wants_notifications = websocket.query_params.get("notifications") == "1"
    # Legacy clients (no ?grids=delta) always receive full grids in every frame.
    delta = websocket.query_params.get("grids") == "delta"
    sent_versions = {}

    def load_notifications():
        current = require_user(websocket)
        if current.id != _user.id:
            raise WebSocketException(code=1008)
        return notification_page(websocket.app.state.database, current.id, limit=20).model_dump(mode="json")

    try:
        while True:
            if time.monotonic() - checked >= 5:
                try:
                    current = await run_in_threadpool(require_user, websocket)
                    if current.id != _user.id:
                        raise WebSocketException(code=1008)
                except WebSocketException as error:
                    await websocket.close(code=error.code)
                    return
                checked = time.monotonic()
            notifications = None
            if pending is not None and pending.done():
                try:
                    notifications = pending.result()
                except WebSocketException as error:
                    await websocket.close(code=error.code)
                    return
                except (SQLAlchemyError, DatabaseConfigurationError):
                    pass
                pending = None
            if wants_notifications and pending is None and time.monotonic() - last_notification_poll >= 2:
                pending = asyncio.create_task(run_in_threadpool(load_notifications))
                last_notification_poll = time.monotonic()
            # Copy + serialization run off the event loop so control endpoints stay responsive.
            text = await run_in_threadpool(
                lambda: encode_frame(websocket.app.state.robot.snapshot(), sent_versions if delta else {}, notifications))
            await websocket.send_text(text)
            # Profile-driven ceiling (NORMAL 2 Hz, LOW_BANDWIDTH 1 Hz) even if a client floods
            # incoming frames. Latest-value only: nothing is queued per client.
            network = getattr(websocket.app.state, "network", None)
            await asyncio.sleep(network.ws_period() if network is not None else .5)
            # Receive/discard frames solely to detect disconnect; incoming data is NEVER a command.
            try:
                await asyncio.wait_for(websocket.receive_text(), timeout=.01)
            except asyncio.TimeoutError:
                continue
    except (WebSocketDisconnect, RuntimeError):
        return
    finally:
        if pending is not None:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)


# Camera authority is scoped to this connection, never a global login flag.
CAMERA_SESSION_RECHECK_SECONDS = 10


@router.websocket('/ws/camera/{channel}')
async def camera_socket(websocket: WebSocket, channel: str, _user=Depends(require_user)):
    if (channel not in ('rgb', 'depth')
            or websocket.headers.get('origin') not in websocket.app.state.settings.cors_origins
            or websocket.app.state.settings.robot_provider != 'jetson_ros'):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    async def verify_session():
        while True:
            await asyncio.sleep(CAMERA_SESSION_RECHECK_SECONDS)
            # A slow database must not stall frames or retain authority indefinitely.
            await asyncio.wait_for(run_in_threadpool(require_user, websocket), timeout=3)

    async def send_frames():
        while True:
            started = time.monotonic()
            data = await websocket.app.state.camera_relay.read(channel)
            if data is None:
                await websocket.send_json({'available': False})
            else:
                await websocket.send_bytes(data)
            # At most one frame in flight for each viewer. Slow viewers drop frames.
            if await asyncio.wait_for(websocket.receive_text(), timeout=4) != 'next':
                raise WebSocketException(code=1008)
            relay = websocket.app.state.camera_relay
            period = relay.period() if hasattr(relay, 'period') else FRAME_PERIOD
            await asyncio.sleep(max(0, period - (time.monotonic() - started)))

    sender = asyncio.create_task(send_frames())
    verifier = asyncio.create_task(verify_session())
    try:
        completed, _ = await asyncio.wait((sender, verifier), return_when=asyncio.FIRST_COMPLETED)
        for task in completed:
            task.result()
    except WebSocketException as error:
        # Stop the sender before sending a close frame.
        sender.cancel()
        await asyncio.gather(sender, return_exceptions=True)
        await websocket.close(code=error.code)
    except asyncio.TimeoutError:
        sender.cancel()
        await asyncio.gather(sender, return_exceptions=True)
        await websocket.close(code=1013)
    except (WebSocketDisconnect, RuntimeError):
        pass
    except Exception:
        sender.cancel()
        await asyncio.gather(sender, return_exceptions=True)
        await websocket.close(code=1013)
    finally:
        sender.cancel()
        verifier.cancel()
        # Finish draining both cancelled tasks even during ASGI disconnect.
        with CancelScope(shield=True):
            await asyncio.gather(sender, verifier, return_exceptions=True)
