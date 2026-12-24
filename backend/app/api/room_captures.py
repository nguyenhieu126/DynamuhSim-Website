"""Jetson room-capture ingest (bearer token, trusted LAN) and cookie-session read APIs."""
from __future__ import annotations

import hmac
import ipaddress
import logging
import threading

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from pydantic import ValidationError
from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartException
from starlette.requests import Request as StarletteRequest

from app.api.auth import CurrentUser, check_origin, require_user
from app.core.permissions import Permission, permits
from app.db.database import DatabaseConfigurationError
from app.db.models import RoomCapture
from app.services.room_captures import (CaptureMetadata, InvalidImage, annotated_image, inspect_jpeg,
                                        public_capture, utc_now, valid_capture_id)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/robot/room-captures", tags=["room-captures"])

MIN_TOKEN_LENGTH = 32
METADATA_LIMIT = 64 * 1024
IMAGE_TYPES = {"image/jpeg", "image/jpg", "image/pjpeg", "application/octet-stream", ""}
_in_flight: set[str] = set()
_in_flight_lock = threading.Lock()


def error(code: int, detail: str, **extra) -> JSONResponse:
    return JSONResponse({"detail": detail, **extra}, status_code=code)


# ---------------------------------------------------------------------------
# Ingest guards.
# ---------------------------------------------------------------------------
def _networks(values):
    return [ipaddress.ip_network(value) for value in values]


def client_address(request: Request, settings) -> ipaddress._BaseAddress | None:
    """Real client IP. X-Forwarded-For is honoured only from configured trusted proxies.

    A forwarded request from any other peer is refused: otherwise a proxy on a private
    Docker network (e.g. the frontend Nginx) would make every remote client look local.
    """
    try:
        peer = ipaddress.ip_address(request.client.host) if request.client else None
    except ValueError:
        return None
    if peer is None:
        return None
    forwarded = request.headers.get("x-forwarded-for")
    proxied = forwarded is not None or "x-real-ip" in request.headers
    if any(peer in network for network in _networks(settings.room_capture_trusted_proxies)):
        if not forwarded:
            return None
        try:
            # Trust only the hop our proxy appended (right-most entry).
            return ipaddress.ip_address(forwarded.split(",")[-1].strip())
        except ValueError:
            return None
    return None if proxied else peer


def configured_token(request: Request) -> str | None:
    value = request.app.state.settings.room_capture_token.get_secret_value()
    if len(value) >= MIN_TOKEN_LENGTH:
        return value
    state = request.app.state
    if not getattr(state, "room_capture_token_warned", False):
        state.room_capture_token_warned = True
        logger.warning("Room capture upload disabled: PBL6_ROOM_CAPTURE_TOKEN is empty or shorter than %d characters.",
                       MIN_TOKEN_LENGTH)
    return None


def bearer_matches(request: Request, expected: str) -> bool:
    scheme, _, supplied = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not supplied:
        return False
    return hmac.compare_digest(supplied.strip().encode(), expected.encode())


async def read_limited(request: Request, limit: int) -> bytes | None:
    """Read the raw body, stopping as soon as it exceeds ``limit`` (chunked uploads too)."""
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


async def part_bytes(part, limit: int) -> bytes | None:
    if isinstance(part, UploadFile):
        data = await part.read(limit + 1)
        return None if len(data) > limit else data
    if isinstance(part, str):
        data = part.encode()
        return None if len(data) > limit else data
    return None


def _insert_capture(database, metadata: CaptureMetadata, image_name: str, width: int, height: int, size: int):
    pose = metadata.robot_pose.model_dump() if metadata.robot_pose else None
    expected = metadata.expected_room
    with database.session() as session:
        session.add(RoomCapture(
            id=metadata.capture_id, goal_id=metadata.goal_id, trigger=metadata.trigger,
            robot_name=metadata.robot_name, captured_at=metadata.captured_at,
            goal_succeeded_at=metadata.goal_succeeded_at, received_at=utc_now(), robot_pose=pose,
            map_name=metadata.map, expected_room=expected.name.strip()[:32] if expected else None,
            expected_room_distance_m=expected.distance_m if expected else None,
            image_path=image_name, image_width=width, image_height=height, image_bytes=size, status="queued",
        ))
        session.commit()


def _existing_status(database, capture_id: str) -> str | None:
    with database.session() as session:
        return session.scalar(select(RoomCapture.status).where(RoomCapture.id == capture_id))


@router.post("", status_code=202, responses={
    200: {"description": "Duplicate capture_id (never produced; 409 is used)"},
    400: {"description": "Idempotency-Key missing or different from metadata.capture_id, malformed multipart"},
    401: {"description": "Missing or wrong bearer token"}, 403: {"description": "Client outside trusted networks"},
    409: {"description": "capture_id already stored; treated as success by Jetson"},
    413: {"description": "Request too large"}, 415: {"description": "Not a JPEG / not multipart"},
    422: {"description": "Invalid metadata"}, 503: {"description": "Temporarily unavailable or token not configured"},
})
async def ingest_capture(request: Request):
    settings = request.app.state.settings
    address = client_address(request, settings)
    if address is None or not any(address in network for network in _networks(settings.room_capture_trusted_networks)):
        return error(403, "Client address is not in PBL6_ROOM_CAPTURE_TRUSTED_NETWORKS.")
    expected_token = configured_token(request)
    if expected_token is None:
        return error(503, "Room capture upload is not configured on this server.")
    if not bearer_matches(request, expected_token):
        return JSONResponse({"detail": "Invalid or missing bearer token."}, status_code=401,
                            headers={"WWW-Authenticate": "Bearer"})
    if not settings.room_recognition_enabled:
        return error(503, "Room recognition is turned off on this server.")
    limit = settings.room_capture_max_bytes
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > limit:
                return error(413, f"Request exceeds {limit} bytes.")
        except ValueError:
            return error(400, "Invalid Content-Length.")
    if not request.headers.get("content-type", "").lower().startswith("multipart/form-data"):
        return error(415, "Expected multipart/form-data with image and metadata parts.")
    body = await read_limited(request, limit)
    if body is None:
        return error(413, f"Request exceeds {limit} bytes.")

    async def replay():
        return {"type": "http.request", "body": body, "more_body": False}

    try:
        import multipart  # noqa: F401  (python-multipart, requirements-server.txt)
        import PIL  # noqa: F401
    except ImportError:
        logger.warning("Room capture upload needs python-multipart and pillow (backend/requirements-server.txt).")
        return error(503, "Capture upload dependencies are not installed on this server.")
    try:
        form = await StarletteRequest(request.scope, replay).form(max_files=2, max_fields=2, max_part_size=METADATA_LIMIT)
    except (StarletteHTTPException, MultiPartException):
        return error(400, "Malformed multipart body.")
    try:
        image_part, metadata_part = form.get("image"), form.get("metadata")
        if metadata_part is None:
            return error(422, "Missing metadata part.")
        raw_metadata = await part_bytes(metadata_part, METADATA_LIMIT)
        if raw_metadata is None:
            return error(422, "Metadata part is too large or invalid.")
        try:
            metadata = CaptureMetadata.model_validate_json(raw_metadata)
        except ValidationError as failure:
            fields = sorted({".".join(str(part) for part in item["loc"]) or "metadata" for item in failure.errors()})
            return error(422, "Invalid metadata.", fields=fields)
        key = request.headers.get("idempotency-key", "").strip()
        if not key or key != metadata.capture_id:
            return error(400, "Idempotency-Key must equal metadata.capture_id.")
        if not isinstance(image_part, UploadFile):
            return error(422, "Missing image file part.")
        content_type = (image_part.content_type or "").split(";")[0].strip().lower()
        if content_type not in IMAGE_TYPES:
            return error(415, "Image part must be image/jpeg.")
        data = await part_bytes(image_part, limit)
    finally:
        await form.close()
    if not data:
        return error(415, "Image part is empty or too large.")

    database = request.app.state.database
    store = request.app.state.room_store
    capture_id = metadata.capture_id
    with _in_flight_lock:
        if capture_id in _in_flight:
            return error(409, "Capture is already being stored.", capture_id=capture_id)
        _in_flight.add(capture_id)
    try:
        try:
            existing = await run_in_threadpool(_existing_status, database, capture_id)
        except (SQLAlchemyError, DatabaseConfigurationError):
            return error(503, "Capture storage is temporarily unavailable.")
        if existing is not None:
            return error(409, "Capture already received.", capture_id=capture_id, status=existing)
        try:
            width, height = await run_in_threadpool(inspect_jpeg, data, settings.room_capture_max_pixels_side)
        except InvalidImage as failure:
            return error(415, str(failure))
        try:
            image_name = await run_in_threadpool(store.write_image, capture_id, data)
        except OSError:
            logger.warning("Room capture %s could not be written to the capture directory.", capture_id)
            return error(503, "Capture storage is temporarily unavailable.")
        try:
            await run_in_threadpool(_insert_capture, database, metadata, image_name, width, height, len(data))
        except IntegrityError:
            return error(409, "Capture already received.", capture_id=capture_id)
        except (SQLAlchemyError, DatabaseConfigurationError):
            await run_in_threadpool(store.remove, capture_id, image_name)
            return error(503, "Capture storage is temporarily unavailable.")
    finally:
        with _in_flight_lock:
            _in_flight.discard(capture_id)
    worker = getattr(request.app.state, "room_worker", None)
    if worker is not None:
        worker.submit(capture_id)
    return JSONResponse({"capture_id": capture_id, "status": "queued"}, status_code=202)


# ---------------------------------------------------------------------------
# Read / manage APIs for signed-in users.
# ---------------------------------------------------------------------------
def require_permission(permission: Permission):
    def dependency(request: Request, user: CurrentUser = Depends(require_user)) -> CurrentUser:
        if request.method not in ("GET", "HEAD"):
            check_origin(request)
        if not permits(user.role, permission):
            raise HTTPException(403, "This account does not have permission for this action.")
        return user
    return dependency


def _load(request: Request, capture_id: str) -> RoomCapture:
    if not valid_capture_id(capture_id):
        raise HTTPException(404, "Capture not found.")
    try:
        with request.app.state.database.session() as session:
            row = session.get(RoomCapture, capture_id)
    except (SQLAlchemyError, DatabaseConfigurationError):
        raise HTTPException(503, "Capture history unavailable.") from None
    if row is None:
        raise HTTPException(404, "Capture not found.")
    return row


@router.get("")
def list_captures(request: Request, _user: CurrentUser = Depends(require_permission(Permission.VIEW_DATA)),
                  limit: int = Query(20, ge=1, le=100), before: str | None = None, goal_id: str | None = None):
    filters = []
    if goal_id is not None:
        if len(goal_id) != 32 or any(char not in "0123456789abcdef" for char in goal_id):
            raise HTTPException(422, "goal_id must be 32 lowercase hex characters.")
        filters.append(RoomCapture.goal_id == goal_id)
    try:
        with request.app.state.database.session() as session:
            if before is not None:
                if not valid_capture_id(before):
                    raise HTTPException(422, "before must be a capture_id.")
                cursor = session.execute(select(RoomCapture.received_at, RoomCapture.id)
                                         .where(RoomCapture.id == before)).first()
                if cursor is None:
                    raise HTTPException(422, "Unknown cursor.")
                filters.append(or_(RoomCapture.received_at < cursor[0],
                                   and_(RoomCapture.received_at == cursor[0], RoomCapture.id < cursor[1])))
            rows = session.scalars(select(RoomCapture).where(*filters)
                                   .order_by(RoomCapture.received_at.desc(), RoomCapture.id.desc())
                                   .limit(limit + 1)).all()
    except (SQLAlchemyError, DatabaseConfigurationError):
        raise HTTPException(503, "Capture history unavailable.") from None
    more = len(rows) > limit
    rows = rows[:limit]
    return {"items": [public_capture(row) for row in rows],
            "next_before": rows[-1].id if more else None, "as_of": utc_now()}


@router.get("/{capture_id}")
def get_capture(capture_id: str, request: Request,
                _user: CurrentUser = Depends(require_permission(Permission.VIEW_DATA))):
    return public_capture(_load(request, capture_id), detail=True)


@router.get("/{capture_id}/image", response_class=FileResponse,
            responses={200: {"content": {"image/jpeg": {}}}})
def get_capture_image(capture_id: str, request: Request, annotated: bool = False,
                      _user: CurrentUser = Depends(require_permission(Permission.VIEW_DATA))):
    row = _load(request, capture_id)
    store = request.app.state.room_store
    try:
        path = annotated_image(store, row) if annotated else store.resolve(row.image_path)
        if not path.is_file():
            raise FileNotFoundError
    except (FileNotFoundError, ValueError):
        raise HTTPException(404, "Capture image not found.") from None
    except OSError:
        raise HTTPException(503, "Capture image unavailable.") from None
    # Annotation changes after reprocessing; the original never changes.
    cache = "private, no-cache" if annotated else "private, max-age=86400"
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": cache, "X-Content-Type-Options": "nosniff"})


@router.post("/{capture_id}/reprocess", status_code=202)
def reprocess_capture(capture_id: str, request: Request,
                      _user: CurrentUser = Depends(require_permission(Permission.OPERATE_ROBOT))):
    row = _load(request, capture_id)
    try:
        with request.app.state.database.session() as session:
            session.execute(update(RoomCapture).where(RoomCapture.id == row.id).values(
                status="queued", result=None, room_id=None, confidence=None, match=None, reads=None,
                timings_ms=None, model_version=None, error_message=None, processed_at=None))
            session.commit()
    except (SQLAlchemyError, DatabaseConfigurationError):
        raise HTTPException(503, "Capture history unavailable.") from None
    request.app.state.room_store.discard_annotated(row.id)
    worker = getattr(request.app.state, "room_worker", None)
    if worker is not None:
        worker.submit(row.id)
    return {"capture_id": row.id, "status": "queued"}


@router.delete("/{capture_id}", status_code=204)
def delete_capture(capture_id: str, request: Request,
                   _user: CurrentUser = Depends(require_permission(Permission.MANAGE_USERS))):
    row = _load(request, capture_id)
    try:
        with request.app.state.database.session() as session:
            stored = session.get(RoomCapture, row.id)
            if stored is not None:
                session.delete(stored)
                session.commit()
    except (SQLAlchemyError, DatabaseConfigurationError):
        raise HTTPException(503, "Capture history unavailable.") from None
    request.app.state.room_store.remove(row.id, row.image_path)
    return Response(status_code=204)
