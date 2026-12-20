"""Room-capture storage, metadata contract and the sequential recognition worker.

Images live on a volume (PBL6_ROOM_CAPTURE_DIR); the database holds metadata and results.
The worker is a single daemon thread that processes one capture at a time through a
runner (child process in production), so OCR never runs on the FastAPI event loop.
"""
from __future__ import annotations

import logging
import os
import queue
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select, update

from app.db.models import RoomCapture
from app.services.room_recognition import OcrError, OcrUnavailable, analyze_reads, conclude, render_annotated

logger = logging.getLogger(__name__)

CAPTURE_ID = re.compile(r"^(manual-)?[0-9a-f]{32}$")
GOAL_ID = re.compile(r"^[0-9a-f]{32}$")
JPEG_MAGIC = b"\xff\xd8\xff"
ACTIVE_STATUSES = ("queued", "processing")


def utc_now():
    return datetime.now(timezone.utc)


def valid_capture_id(value: str) -> bool:
    return isinstance(value, str) and CAPTURE_ID.fullmatch(value) is not None


# ---------------------------------------------------------------------------
# Jetson -> backend metadata, schema v1. Unknown fields are ignored on purpose.
# ---------------------------------------------------------------------------
class _Lenient(BaseModel):
    model_config = ConfigDict(extra="ignore", allow_inf_nan=False, hide_input_in_errors=True)


class CaptureImageInfo(_Lenient):
    width: int | None = Field(default=None, ge=1, le=65535)
    height: int | None = Field(default=None, ge=1, le=65535)
    encoding: str | None = Field(default=None, max_length=32)
    frame_id: str | None = Field(default=None, max_length=128)


class CapturePose(_Lenient):
    frame_id: str | None = Field(default=None, max_length=64)
    x: float
    y: float
    yaw: float


class ExpectedRoom(_Lenient):
    name: str = Field(min_length=1, max_length=32)
    distance_m: float | None = Field(default=None, ge=0, le=1e6)


class CaptureMetadata(_Lenient):
    schema_version: Literal[1]
    capture_id: str
    trigger: Literal["nav_goal_succeeded", "manual"]
    goal_id: str | None = None
    robot_name: str = Field(min_length=1, max_length=64)
    captured_at: AwareDatetime
    goal_succeeded_at: AwareDatetime | None = None
    image: CaptureImageInfo | None = None
    robot_pose: CapturePose | None = None
    map: str | None = Field(default=None, max_length=255)
    expected_room: ExpectedRoom | None = None

    @field_validator("capture_id")
    @classmethod
    def capture_id_format(cls, value):
        if not valid_capture_id(value):
            raise ValueError("capture_id must match ^(manual-)?[0-9a-f]{32}$")
        return value

    @field_validator("goal_id")
    @classmethod
    def goal_id_format(cls, value):
        if value is not None and GOAL_ID.fullmatch(value) is None:
            raise ValueError("goal_id must be 32 lowercase hex characters")
        return value

    @model_validator(mode="after")
    def manual_has_no_goal(self):
        if self.trigger == "manual" and self.goal_id is not None:
            raise ValueError("manual captures must have goal_id null")
        return self


class InvalidImage(ValueError):
    pass


def inspect_jpeg(data: bytes, max_side: int) -> tuple[int, int]:
    """Return (width, height) of a real, fully decodable baseline/progressive JPEG."""
    if not data.startswith(JPEG_MAGIC):
        raise InvalidImage("Image is not a JPEG (bad magic bytes).")
    from PIL import Image
    try:
        with Image.open(BytesIO(data)) as image:
            if image.format != "JPEG":
                raise InvalidImage("Image is not a JPEG.")
            width, height = image.size
            # Check the header size before decoding pixels (decompression-bomb guard).
            if not (0 < width <= max_side and 0 < height <= max_side):
                raise InvalidImage(f"Image dimensions {width}x{height} exceed {max_side}x{max_side}.")
            image.load()
    except InvalidImage:
        raise
    except Exception:
        raise InvalidImage("JPEG cannot be decoded.") from None
    return width, height


# ---------------------------------------------------------------------------
# File storage. Paths are built only from validated capture ids.
# ---------------------------------------------------------------------------
class CaptureStore:
    def __init__(self, root: Path | str):
        self.root = Path(root)

    def _path(self, name: str) -> Path:
        root = self.root.resolve()
        path = (root / name).resolve()
        if path.parent != root:
            raise ValueError("Capture path escapes the capture directory.")
        return path

    def image_name(self, capture_id: str) -> str:
        if not valid_capture_id(capture_id):
            raise ValueError("Invalid capture id.")
        return f"{capture_id}.jpg"

    def annotated_name(self, capture_id: str) -> str:
        if not valid_capture_id(capture_id):
            raise ValueError("Invalid capture id.")
        return f"{capture_id}.annotated.jpg"

    def resolve(self, name: str) -> Path:
        return self._path(name)

    def write_image(self, capture_id: str, data: bytes) -> str:
        name = self.image_name(capture_id)
        self.root.mkdir(parents=True, exist_ok=True)
        final = self._path(name)
        temporary = self._path(f".{capture_id}.{secrets.token_hex(6)}.tmp")
        try:
            with open(temporary, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, final)
        finally:
            if temporary.exists():
                temporary.unlink()
        return name

    def write_annotated(self, capture_id: str, data: bytes) -> Path:
        final = self._path(self.annotated_name(capture_id))
        temporary = self._path(f".{capture_id}.{secrets.token_hex(6)}.tmp")
        try:
            temporary.write_bytes(data)
            os.replace(temporary, final)
        finally:
            if temporary.exists():
                temporary.unlink()
        return final

    def discard_annotated(self, capture_id: str):
        self._path(self.annotated_name(capture_id)).unlink(missing_ok=True)

    def remove(self, capture_id: str, image_name: str | None = None):
        for name in {image_name or self.image_name(capture_id), self.annotated_name(capture_id)}:
            try:
                self._path(name).unlink(missing_ok=True)
            except ValueError:
                logger.warning("Refused to delete a capture file outside the capture directory.")

    def purge_stale_temporaries(self, older_than_s: float = 3600):
        if not self.root.is_dir():
            return
        cutoff = time.time() - older_than_s
        for path in self.root.glob(".*.tmp"):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink(missing_ok=True)
            except OSError:
                pass


def annotated_image(store: CaptureStore, row: RoomCapture) -> Path:
    """Render (once) and cache the annotated JPEG next to the original."""
    path = store.resolve(store.annotated_name(row.id))
    if path.is_file():
        return path
    data = render_annotated(store.resolve(row.image_path), row.reads)
    return store.write_annotated(row.id, data)


def sanitize_error(error: BaseException) -> str:
    text = str(error) or type(error).__name__
    return text.replace("\n", " ")[:500]


# ---------------------------------------------------------------------------
# Worker.
# ---------------------------------------------------------------------------
_STOP = object()


class RoomCaptureWorker:
    def __init__(self, database, settings, store: CaptureStore, runner, notifier=None,
                 retention_interval_s: float = 3600, startup_delay_s: float = 2.0):
        self.database = database
        self.settings = settings
        self.store = store
        self.runner = runner
        self.notifier = notifier
        self.retention_interval_s = retention_interval_s
        # Recovery and preload run in the worker thread after this delay, so backend
        # readiness never waits on capture-queue I/O or model loading.
        self.startup_delay_s = startup_delay_s
        self._recover = True
        self._stopping = threading.Event()
        self._queue: queue.Queue = queue.Queue()
        self._pending: set[str] = set()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._last_purge = 0.0
        self.idle = threading.Event()
        self.idle.set()

    # -- lifecycle ----------------------------------------------------------
    def start(self, *, recover: bool = True):
        if self._thread is not None:
            return
        self._recover = recover
        self._thread = threading.Thread(target=self._run, name="room-capture-worker", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 10):
        self._stopping.set()
        self._queue.put(_STOP)
        if self._thread is not None:
            self._thread.join(timeout)
        close = getattr(self.runner, "close", None)
        if close:
            close()

    def submit(self, capture_id: str) -> bool:
        with self._lock:
            if capture_id in self._pending:
                return False
            self._pending.add(capture_id)
            self.idle.clear()
        self._queue.put(capture_id)
        return True

    def recover(self) -> int:
        """Re-enqueue captures left queued/processing by a previous backend process."""
        with self.database.session() as session:
            ids = session.scalars(select(RoomCapture.id).where(RoomCapture.status.in_(ACTIVE_STATUSES))
                                  .order_by(RoomCapture.received_at, RoomCapture.id)).all()
        for capture_id in ids:
            self.submit(capture_id)
        return len(ids)

    def wait_idle(self, timeout: float) -> bool:
        return self.idle.wait(timeout)

    def _startup(self):
        if self._stopping.wait(self.startup_delay_s):
            return
        if self._recover:
            try:
                count = self.recover()
                if count:
                    logger.info("Re-queued %d unfinished room capture(s).", count)
            except Exception:
                logger.warning("Room capture recovery unavailable; queued captures resume on next start.")
        if self.settings.room_ocr_preload:
            try:
                version = self.runner.preload(max(self.settings.room_ocr_timeout_s, 300))
                logger.info("Room OCR models preloaded (%s).", version)
            except Exception as error:
                logger.warning("Room OCR preload failed: %s", sanitize_error(error))

    def _run(self):
        self._startup()
        while True:
            try:
                item = self._queue.get(timeout=min(self.retention_interval_s, 60))
            except queue.Empty:
                item = None
            if item is _STOP:
                return
            try:
                if item is not None:
                    self.process(item)
            except OcrUnavailable as error:
                logger.warning("Room OCR unavailable: %s", sanitize_error(error))
            except Exception:
                # Never let one capture (or a DB outage) kill the worker thread.
                logger.exception("Room capture worker iteration failed.")
            finally:
                with self._lock:
                    if self._queue.empty() and not self._pending:
                        self.idle.set()
            if time.monotonic() - self._last_purge >= self.retention_interval_s:
                self._last_purge = time.monotonic()
                try:
                    self.purge_expired()
                except Exception:
                    logger.warning("Room capture retention cleanup unavailable.")

    # -- processing -----------------------------------------------------------
    def process(self, capture_id: str) -> str | None:
        """Process one capture synchronously. Returns the final status, or None if skipped."""
        with self._lock:
            self._pending.discard(capture_id)
        with self.database.session() as session:
            claimed = session.execute(update(RoomCapture).where(
                RoomCapture.id == capture_id, RoomCapture.status.in_(ACTIVE_STATUSES),
            ).values(status="processing").returning(RoomCapture.id)).scalar()
            session.commit()
            if claimed is None:
                return None
            row = session.get(RoomCapture, capture_id)
            image_name, expected = row.image_path, row.expected_room
        settings = self.settings
        started = time.perf_counter()
        try:
            raw = self.runner.recognize(self.store.resolve(image_name), settings.room_ocr_timeout_s)
            reads = analyze_reads(raw.get("reads", []), pattern=settings.room_pattern, allowed=settings.room_allowed)
            conclusion = conclude(reads, expected, settings.room_min_confidence, settings.room_pattern)
            timings = dict(raw.get("timings_ms") or {})
            timings["worker_total"] = round((time.perf_counter() - started) * 1000, 1)
            values = dict(status="done", result=conclusion.result, room_id=conclusion.room_id,
                          confidence=conclusion.confidence, match=conclusion.match, reads=reads,
                          timings_ms=timings, model_version=str(raw.get("model_version") or "unknown")[:128],
                          error_message=None, processed_at=utc_now())
        except Exception as error:
            if not isinstance(error, OcrError):
                logger.exception("Room recognition failed for capture %s.", capture_id)
            values = dict(status="error", result=None, room_id=None, confidence=None, match=None,
                          reads=None, error_message=sanitize_error(error), processed_at=utc_now(),
                          timings_ms={"worker_total": round((time.perf_counter() - started) * 1000, 1)})
        with self.database.session() as session:
            # A reprocess request while we were running resets status to queued: drop this result.
            stored = session.execute(update(RoomCapture).where(
                RoomCapture.id == capture_id, RoomCapture.status == "processing",
            ).values(**values).returning(RoomCapture.id)).scalar()
            session.commit()
            if stored is None:
                return None
            row = session.get(RoomCapture, capture_id)
        try:
            self.store.discard_annotated(capture_id)
        except (OSError, ValueError):
            pass
        if values["status"] == "done" and self.notifier is not None:
            try:
                self.notifier(row)
            except Exception:
                logger.warning("Room capture notification unavailable for %s.", capture_id)
        return values["status"]

    def purge_expired(self, now: datetime | None = None) -> int:
        days = self.settings.room_capture_retention_days
        self.store.purge_stale_temporaries()
        if days <= 0:
            return 0
        cutoff = (now or utc_now()) - timedelta(days=days)
        removed = 0
        while True:
            with self.database.session() as session:
                rows = session.execute(select(RoomCapture.id, RoomCapture.image_path).where(
                    RoomCapture.received_at < cutoff, RoomCapture.status.not_in(ACTIVE_STATUSES),
                ).order_by(RoomCapture.received_at).limit(200)).all()
                if not rows:
                    return removed
                for capture_id, image_name in rows:
                    self.store.remove(capture_id, image_name)
                    session.delete(session.get(RoomCapture, capture_id))
                session.commit()
                removed += len(rows)


def public_capture(row: RoomCapture, *, detail: bool = False) -> dict:
    data = {
        "capture_id": row.id, "goal_id": row.goal_id, "trigger": row.trigger, "robot_name": row.robot_name,
        "captured_at": row.captured_at, "goal_succeeded_at": row.goal_succeeded_at, "received_at": row.received_at,
        "robot_pose": row.robot_pose, "map_name": row.map_name, "expected_room": row.expected_room,
        "expected_room_distance_m": row.expected_room_distance_m,
        "image": {"width": row.image_width, "height": row.image_height, "bytes": row.image_bytes},
        "status": row.status, "result": row.result, "room_id": row.room_id, "confidence": row.confidence,
        "match": row.match, "model_version": row.model_version, "error_message": row.error_message,
        "processed_at": row.processed_at, "timings_ms": row.timings_ms,
    }
    if detail:
        data["reads"] = row.reads or []
    return data

