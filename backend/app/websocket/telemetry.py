import asyncio
import time

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect, WebSocketException

from starlette.concurrency import run_in_threadpool
from app.api.auth import require_user

router = APIRouter()


@router.websocket("/ws/telemetry")
async def telemetry_socket(websocket: WebSocket, _user=Depends(require_user)):
    origin = websocket.headers.get("origin")
    if origin not in websocket.app.state.settings.cors_origins:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    checked = time.monotonic()
    try:
        while True:
            if time.monotonic() - checked >= 5:
                try:
                    await run_in_threadpool(require_user, websocket)
                except WebSocketException as error:
                    await websocket.close(code=error.code)
                    return
                checked = time.monotonic()
            snapshot = websocket.app.state.robot.snapshot()
            await websocket.send_json(snapshot.model_dump(mode="json"))
            # Fixed 2 Hz ceiling even if a client floods incoming frames. No queue.
            await asyncio.sleep(.5)
            # Receive/discard frames solely to detect disconnect; incoming data is NEVER a command.
            try:
                await asyncio.wait_for(websocket.receive_text(), timeout=.01)
            except asyncio.TimeoutError:
                continue
    except (WebSocketDisconnect, RuntimeError):
        return
