"""Jetson room-capture ingest contract, worker, notifications and read APIs.

A fake OCR engine stands in for DBNet/TrOCR; SQLite in memory stands in for PostgreSQL.
"""
import io
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.auth import COOKIE, digest
from app.core.config import Settings
from app.db.models import AuthSession, Base, Notification, Role, RoomCapture, User, UserStatus
from app.main import create_app
from app.services.room_captures import CaptureStore, RoomCaptureWorker
from app.services.room_recognition import InlineRunner, OcrUnavailable

TOKEN = "t" * 40
CID = "31293fc4e29b4691972432a4af332254"
LAN = ("192.168.1.20", 50000)
ORIGIN = {"Origin": "http://localhost:8080"}
SESSIONS = {Role.ADMIN: "a" * 43, Role.OPERATOR: "o" * 43, Role.VIEWER: "v" * 43}


class FakeEngine:
    version = "fake-ocr/1"

    def __init__(self):
        self.texts = [("E2104", 0.93)]
        self.gate = None
        self.failure = None
        self.calls = 0

    def load(self):
        pass

    def run(self, image_path):
        self.calls += 1
        assert Path(image_path).is_file()
        if self.gate is not None:
            assert self.gate.wait(10)
        if self.failure is not None:
            raise self.failure
        return {"reads": [{"box": [[200, 190], [430, 190], [430, 250], [200, 250]], "det_score": 0.9,
                           "text": text, "confidence": confidence} for text, confidence in self.texts],
                "timings_ms": {"det": 1.0, "rec": 2.0, "total": 3.0}, "model_version": self.version}


def jpeg(width=640, height=480, color=(20, 70, 160)):
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, "JPEG")
    return buffer.getvalue()


def png():
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48)).save(buffer, "PNG")
    return buffer.getvalue()


def metadata(capture_id=CID, **overrides):
    data = {
        "schema_version": 1, "capture_id": capture_id, "trigger": "nav_goal_succeeded",
        "goal_id": capture_id[-32:], "robot_name": "PBL6-01",
        "captured_at": "2026-12-20T06:39:44.295Z", "goal_succeeded_at": "2026-12-20T06:39:43.163Z",
        "image": {"width": 640, "height": 480, "encoding": "jpeg", "frame_id": "camera_color_optical_frame"},
        "robot_pose": {"frame_id": "map", "x": 2.0, "y": 2.25, "yaw": 1.5708},
        "map": "corridor_new.yaml", "expected_room": {"name": "E2.104", "distance_m": 0.05},
    }
    data.update(overrides)
    return data


def upload(client, meta=None, image=None, *, token=TOKEN, key="auto", content_type="image/jpeg", headers=None):
    meta = metadata() if meta is None else meta
    request_headers = dict(headers or {})
    if token is not None:
        request_headers["Authorization"] = f"Bearer {token}"
    if key == "auto":
        key = meta.get("capture_id") if isinstance(meta, dict) else CID
    if key is not None:
        request_headers["Idempotency-Key"] = key
    body = meta if isinstance(meta, str) else json.dumps(meta)
    files = {"image": ("capture.jpg", jpeg() if image is None else image, content_type),
             "metadata": (None, body, "application/json")}
    return client.post("/api/robot/room-captures", files=files, headers=request_headers)


@pytest.fixture
def env(tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    now = datetime.now(timezone.utc) - timedelta(days=1)
    with Session(engine) as session:
        for role, token in SESSIONS.items():
            user = User(email=f"{role.value.lower()}@example.com", full_name=role.value, password_hash="test",
                        role=role, status=UserStatus.ACTIVE,
                        email_verified_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
            session.add(user)
            session.flush()
            session.add(AuthSession(user_id=user.id, token_hash=digest(token),
                                    expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
        session.commit()
    fake = FakeEngine()
    base = dict(_env_file=None, database_url=None, room_capture_token=TOKEN,
                room_capture_dir=tmp_path / "captures", room_capture_max_bytes=256 * 1024, room_ocr_timeout_s=2)

    def build(**overrides):
        app = create_app(Settings(**{**base, **overrides}), room_runner=InlineRunner(fake))
        app.state.database._engine = engine
        # Several apps share one in-memory database; shutdown must not dispose it.
        app.state.database.dispose = lambda: None
        return app

    yield {"engine": engine, "fake": fake, "build": build, "dir": tmp_path / "captures"}
    engine.dispose()


@pytest.fixture
def client(env):
    with TestClient(env["build"](), client=LAN) as test_client:
        yield test_client


def rows(engine, model=RoomCapture):
    with Session(engine) as session:
        return session.scalars(select(model)).all()


def wait_done(client, capture_id=CID, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        client.app.state.room_worker.wait_idle(0.2)
        with Session(client.app.state.database._engine) as session:
            status = session.scalar(select(RoomCapture.status).where(RoomCapture.id == capture_id))
        if status in ("done", "error"):
            return status
    raise AssertionError(f"capture {capture_id} not processed")


# ---------------------------------------------------------------------------
# Ingest contract.
# ---------------------------------------------------------------------------
def test_upload_returns_202_before_ocr_then_records_result_and_notifies(client, env):
    env["fake"].gate = threading.Event()
    response = upload(client)
    assert response.status_code == 202
    assert response.json() == {"capture_id": CID, "status": "queued"}
    client.cookies.set(COOKIE, SESSIONS[Role.VIEWER])
    pending = client.get(f"/api/robot/room-captures/{CID}").json()
    assert pending["status"] in ("queued", "processing") and pending["result"] is None
    env["fake"].gate.set()
    assert wait_done(client) == "done"
    detail = client.get(f"/api/robot/room-captures/{CID}").json()
    assert (detail["result"], detail["room_id"], detail["match"]) == ("recognized", "E2.104", "match")
    assert detail["confidence"] == pytest.approx(0.93)
    assert detail["model_version"] == "fake-ocr/1"
    assert detail["reads"][0]["text"] == "E2104" and detail["reads"][0]["corrected"] is False
    assert {"det", "rec", "total", "worker_total"} <= set(detail["timings_ms"])
    assert "image_path" not in detail and detail["robot_pose"]["x"] == 2.0
    stored = rows(env["engine"])[0]
    assert (env["dir"] / stored.image_path).is_file() and stored.image_bytes > 0
    assert stored.received_at is not None and stored.goal_id == CID
    notes = rows(env["engine"], Notification)
    assert {note.type for note in notes} == {"ROOM_RECOGNIZED"}
    assert len(notes) == 2  # ADMIN + OPERATOR recipients
    assert notes[0].event_id == f"ROOM_CAPTURE:{CID}" and notes[0].title == "Robot đã tới phòng E2.104"
    assert notes[0].email_status == "NOT_REQUIRED"
    assert notes[0].event_metadata["goal_id"] == CID and notes[0].event_metadata["expected_room"] == "E2.104"


def test_authentication_and_server_configuration(client, env):
    assert upload(client, token=None).status_code == 401
    wrong = upload(client, token="x" * 40)
    assert wrong.status_code == 401 and wrong.headers["www-authenticate"] == "Bearer"
    assert TOKEN not in wrong.text
    for configured in ("", "short-token"):
        with TestClient(env["build"](room_capture_token=configured), client=LAN) as unconfigured:
            assert upload(unconfigured).status_code == 503
    assert rows(env["engine"]) == []


def test_only_trusted_networks_and_trusted_proxies(env):
    with TestClient(env["build"](), client=("8.8.8.8", 4000)) as outside:
        assert upload(outside).status_code == 403
    with TestClient(env["build"](), client=("172.18.0.5", 4000)) as via_untrusted_proxy:
        # A private-network proxy must not launder a public client address.
        assert upload(via_untrusted_proxy, headers={"X-Forwarded-For": "8.8.8.8"}).status_code == 403
    proxy = env["build"](room_capture_trusted_proxies="172.18.0.0/16")
    with TestClient(proxy, client=("172.18.0.5", 4000)) as via_proxy:
        assert upload(via_proxy, headers={"X-Forwarded-For": "1.2.3.4, 8.8.8.8"}).status_code == 403
        assert upload(via_proxy).status_code == 403  # proxy without forwarding header
        assert upload(via_proxy, headers={"X-Forwarded-For": "8.8.8.8, 192.168.1.20"}).status_code == 202
    with TestClient(env["build"](room_capture_trusted_networks="10.9.0.0/16"), client=LAN) as narrowed:
        assert upload(narrowed, meta=metadata("a" * 32)).status_code == 403


def test_size_and_image_format_limits(client, env):
    noisy = io.BytesIO()
    Image.effect_noise((900, 700), 120).convert("RGB").save(noisy, "JPEG", quality=95)
    assert len(noisy.getvalue()) > 256 * 1024
    assert upload(client, image=noisy.getvalue()).status_code == 413
    assert upload(client, image=png()).status_code == 415                       # PNG bytes as image/jpeg
    assert upload(client, image=jpeg(), content_type="image/png").status_code == 415
    assert upload(client, image=b"\xff\xd8\xff\xe0" + b"garbage" * 100).status_code == 415
    assert upload(client, image=jpeg()[:200]).status_code == 415               # truncated
    assert upload(client, image=b"").status_code == 415
    with TestClient(env["build"](room_capture_max_pixels_side=1024), client=LAN) as small:
        assert upload(small, image=jpeg(1100, 20)).status_code == 415
    not_multipart = client.post("/api/robot/room-captures", content=jpeg(),
                                headers={"Authorization": f"Bearer {TOKEN}", "Idempotency-Key": CID,
                                         "Content-Type": "image/jpeg"})
    assert not_multipart.status_code == 415
    assert rows(env["engine"]) == []
    assert not env["dir"].exists() or not any(env["dir"].iterdir())


@pytest.mark.parametrize("meta", [
    metadata(schema_version=2),
    metadata(capture_id="31293FC4E29B4691972432A4AF332254"),
    metadata(capture_id="../../etc/passwd"),
    metadata(capture_id="../" + "a" * 29),
    metadata(trigger="nav_goal_cancelled"),
    metadata(trigger="manual"),                                    # manual must have goal_id null
    metadata(goal_id="not-a-goal"),
    metadata(captured_at="2026-12-20T06:39:44"),                   # timezone required
    metadata(robot_pose={"frame_id": "map", "x": "left", "y": 0, "yaw": 0}),
    {k: v for k, v in metadata().items() if k != "robot_name"},
    "{not json",
])
def test_invalid_metadata_is_422(client, env, meta):
    key = meta.get("capture_id") if isinstance(meta, dict) else CID
    assert upload(client, meta=meta, key=key).status_code == 422
    assert rows(env["engine"]) == []
    assert not env["dir"].exists() or not any(env["dir"].iterdir())
    assert not (env["dir"].parent / "etc").exists()


def test_v1_ignores_unknown_fields_and_accepts_nullable_hints(client, env):
    manual = "manual-" + "b" * 32
    meta = metadata(manual, trigger="manual", goal_id=None, robot_pose=None, map=None,
                    goal_succeeded_at=None, expected_room=None, future_field={"x": 1}, image=None)
    assert upload(client, meta=meta).status_code == 202
    assert wait_done(client, manual) == "done"
    stored = rows(env["engine"])[0]
    assert (stored.trigger, stored.goal_id, stored.match, stored.expected_room) == ("manual", None, "no_expected", None)
    assert stored.image_path == f"{manual}.jpg"


def test_idempotency_key_must_match(client, env):
    assert upload(client, key="a" * 32).status_code == 400
    assert upload(client, key=None).status_code == 400
    assert rows(env["engine"]) == []


def test_duplicate_capture_is_409_without_second_record_or_reprocessing(client, env):
    assert upload(client).status_code == 202
    wait_done(client)
    calls = env["fake"].calls
    again = upload(client, image=jpeg(color=(255, 0, 0)))
    assert again.status_code == 409 and again.json()["capture_id"] == CID
    assert len(rows(env["engine"])) == 1
    assert env["fake"].calls == calls
    assert len(rows(env["engine"], Notification)) == 2


def test_database_outage_is_a_transient_503(env, tmp_path):
    broken = env["build"]()
    with TestClient(broken, client=LAN) as client:
        broken.state.database._engine = create_engine(f"sqlite:///{tmp_path}/missing/db.sqlite")
        assert upload(client).status_code == 503


# ---------------------------------------------------------------------------
# Worker.
# ---------------------------------------------------------------------------
def insert(engine, capture_id, store_dir, *, expected="E2.104", status="queued", received_at=None):
    store = CaptureStore(store_dir)
    name = store.write_image(capture_id, jpeg())
    with Session(engine) as session:
        session.add(RoomCapture(id=capture_id, goal_id=capture_id, trigger="nav_goal_succeeded", robot_name="PBL6-01",
                                captured_at=datetime(2026, 12, 20, 6, 39, tzinfo=timezone.utc),
                                received_at=received_at or datetime.now(timezone.utc), expected_room=expected,
                                image_path=name, image_width=640, image_height=480, image_bytes=10, status=status))
        session.commit()
    return store


def make_worker(env, policy="none", **overrides):
    from app.db.database import Database
    from app.services.notifications import record_room_capture
    settings = Settings(_env_file=None, room_ocr_timeout_s=1, **overrides)
    database = Database(settings)
    database._engine = env["engine"]
    worker = RoomCaptureWorker(database, settings, CaptureStore(env["dir"]), InlineRunner(env["fake"]),
                               notifier=lambda row: record_room_capture(database, row, policy), startup_delay_s=0)
    return worker


@pytest.mark.parametrize("texts, expected, result, match, note", [
    ([("E2.104", 0.95)], "E2.104", "recognized", "match", "ROOM_RECOGNIZED"),
    ([("E2.104", 0.95)], None, "recognized", "no_expected", "ROOM_RECOGNIZED"),
    ([("E2.104", 0.95)], "E2.105", "recognized", "mismatch", "ROOM_UNVERIFIED"),
    ([("32.104", 0.95)], "E2.104", "uncertain", "match", "ROOM_UNVERIFIED"),
    ([("E2.104", 0.40)], "E2.104", "uncertain", "match", "ROOM_UNVERIFIED"),
    ([("E2.104", 0.9), ("E2.106", 0.9)], "E2.104", "uncertain", "match", "ROOM_UNVERIFIED"),
    ([("EXIT", 0.99)], "E2.104", "not_found", None, "ROOM_UNVERIFIED"),
])
def test_worker_conclusions_and_notification_types(env, texts, expected, result, match, note):
    env["fake"].texts = texts
    insert(env["engine"], CID, env["dir"], expected=expected)
    assert make_worker(env).process(CID) == "done"
    stored = rows(env["engine"])[0]
    assert (stored.status, stored.result, stored.match) == ("done", result, match)
    assert stored.processed_at is not None and stored.error_message is None
    notes = rows(env["engine"], Notification)
    assert {n.type for n in notes} == {note}
    assert {n.severity for n in notes} == {"SUCCESS" if note == "ROOM_RECOGNIZED" else "WARNING"}
    if note == "ROOM_UNVERIFIED" and expected:
        assert expected in notes[0].message


def test_email_policy_controls_room_notifications(env):
    env["fake"].texts = [("EXIT", 0.9)]
    insert(env["engine"], CID, env["dir"])
    make_worker(env, policy="unverified").process(CID)
    assert {n.email_status for n in rows(env["engine"], Notification)} == {"PENDING"}
    env["fake"].texts = [("E2.104", 0.9)]
    other = "c" * 32
    insert(env["engine"], other, env["dir"])
    make_worker(env, policy="unverified").process(other)
    with Session(env["engine"]) as session:
        assert set(session.scalars(select(Notification.email_status).where(
            Notification.event_id == f"ROOM_CAPTURE:{other}"))) == {"NOT_REQUIRED"}


def test_failures_mark_error_and_worker_thread_survives(env):
    worker = make_worker(env)
    insert(env["engine"], CID, env["dir"])
    second = "d" * 32
    insert(env["engine"], second, env["dir"])
    env["fake"].failure = RuntimeError("boom in model")
    worker.start(recover=False)
    try:
        worker.submit(CID)
        assert worker.wait_idle(5)
        with Session(env["engine"]) as session:
            failed = session.get(RoomCapture, CID)
            assert failed.status == "error" and "boom in model" in failed.error_message
        env["fake"].failure = OcrUnavailable("OCR dependencies are not installed (torch).")
        third = "e" * 32
        insert(env["engine"], third, env["dir"])
        worker.submit(third)
        assert worker.wait_idle(5)
        env["fake"].failure = None
        worker.submit(second)
        assert worker.wait_idle(5)
        with Session(env["engine"]) as session:
            assert session.get(RoomCapture, third).error_message.startswith("OCR dependencies are not installed")
            assert session.get(RoomCapture, second).status == "done"
        assert worker._thread.is_alive()
        assert rows(env["engine"], Notification) and all(n.event_id.endswith(second) for n in rows(env["engine"], Notification))
    finally:
        worker.stop()


def test_timeout_marks_error(env):
    env["fake"].gate = threading.Event()
    insert(env["engine"], CID, env["dir"])
    worker = make_worker(env)
    started = time.monotonic()
    assert worker.process(CID) == "error"
    env["fake"].gate.set()
    assert time.monotonic() - started < 5
    assert "exceeded" in rows(env["engine"])[0].error_message


def test_queued_and_processing_captures_are_recovered_after_restart(env):
    insert(env["engine"], CID, env["dir"], status="processing")
    other = "f" * 32
    insert(env["engine"], other, env["dir"], status="queued")
    done = "0" * 32
    insert(env["engine"], done, env["dir"], status="done")
    worker = make_worker(env)
    worker.start()
    try:
        deadline = time.monotonic() + 5
        while env["fake"].calls < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert worker.wait_idle(5)
    finally:
        worker.stop()
    statuses = {row.id: row.status for row in rows(env["engine"])}
    assert statuses == {CID: "done", other: "done", done: "done"}
    assert env["fake"].calls == 2


def test_retention_removes_old_records_and_files(env):
    old = "1" * 32
    insert(env["engine"], old, env["dir"], status="done", received_at=datetime.now(timezone.utc) - timedelta(days=40))
    insert(env["engine"], CID, env["dir"], status="done")
    stale_tmp = env["dir"] / ".x.tmp"
    stale_tmp.write_bytes(b"x")
    import os
    os.utime(stale_tmp, (time.time() - 7200, time.time() - 7200))
    worker = make_worker(env, room_capture_retention_days=30)
    assert worker.purge_expired() == 1
    assert [row.id for row in rows(env["engine"])] == [CID]
    assert not (env["dir"] / f"{old}.jpg").exists() and (env["dir"] / f"{CID}.jpg").exists()
    assert not stale_tmp.exists()
    assert make_worker(env, room_capture_retention_days=0).purge_expired(
        datetime.now(timezone.utc) + timedelta(days=999)) == 0


# ---------------------------------------------------------------------------
# Read APIs.
# ---------------------------------------------------------------------------
def test_read_api_permissions_image_and_pagination(client, env):
    ids = [f"{n:032x}" for n in range(1, 4)]
    for capture_id in ids:
        assert upload(client, meta=metadata(capture_id)).status_code == 202
        wait_done(client, capture_id)
    assert client.get("/api/robot/room-captures").status_code == 401
    client.cookies.set(COOKIE, SESSIONS[Role.VIEWER])
    first = client.get("/api/robot/room-captures?limit=2").json()
    assert [item["capture_id"] for item in first["items"]] == ids[::-1][:2]
    second = client.get(f"/api/robot/room-captures?limit=2&before={first['next_before']}").json()
    assert [item["capture_id"] for item in second["items"]] == [ids[0]] and second["next_before"] is None
    assert [i["capture_id"] for i in client.get(f"/api/robot/room-captures?goal_id={ids[1]}").json()["items"]] == [ids[1]]
    assert client.get("/api/robot/room-captures?goal_id=../x").status_code == 422
    assert "reads" not in first["items"][0]

    image = client.get(f"/api/robot/room-captures/{ids[0]}/image")
    assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"
    assert image.headers["cache-control"].startswith("private")
    assert image.content.startswith(b"\xff\xd8\xff")
    annotated = client.get(f"/api/robot/room-captures/{ids[0]}/image?annotated=true")
    assert annotated.status_code == 200 and annotated.content != image.content
    assert annotated.headers["cache-control"].startswith("private")
    assert client.get("/api/robot/room-captures/..%2F..%2Fetc%2Fpasswd").status_code == 404
    assert client.get("/api/robot/room-captures/" + "9" * 32).status_code == 404
    assert client.get("/api/robot/room-captures").headers["cache-control"] == "no-store"

    assert client.post(f"/api/robot/room-captures/{ids[0]}/reprocess", headers=ORIGIN).status_code == 403
    assert client.delete(f"/api/robot/room-captures/{ids[0]}", headers=ORIGIN).status_code == 403
    client.cookies.set(COOKIE, SESSIONS[Role.OPERATOR])
    assert client.post(f"/api/robot/room-captures/{ids[0]}/reprocess").status_code == 403   # Origin required
    env["fake"].texts = [("E2.105", 0.9)]
    assert client.post(f"/api/robot/room-captures/{ids[0]}/reprocess", headers=ORIGIN).status_code == 202
    assert wait_done(client, ids[0]) == "done"
    assert client.get(f"/api/robot/room-captures/{ids[0]}").json()["room_id"] == "E2.105"
    assert client.delete(f"/api/robot/room-captures/{ids[0]}", headers=ORIGIN).status_code == 403
    client.cookies.set(COOKIE, SESSIONS[Role.ADMIN])
    assert client.delete(f"/api/robot/room-captures/{ids[0]}", headers=ORIGIN).status_code == 204
    assert client.get(f"/api/robot/room-captures/{ids[0]}").status_code == 404
    assert not (env["dir"] / f"{ids[0]}.jpg").exists()
    # Reprocessing never re-notifies: one event id per capture.
    with Session(env["engine"]) as session:
        assert session.scalar(select(func.count()).select_from(Notification).where(
            Notification.event_id == f"ROOM_CAPTURE:{ids[0]}")) == 2
