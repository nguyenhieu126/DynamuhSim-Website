"""Persist trusted robot events separately from the email delivery worker."""
from datetime import datetime, timedelta, timezone
from html import escape
import logging
import re
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, or_, select, update

from app.db.models import Notification, Role, User, UserStatus
from app.db.transactions import transaction_locks
from app.services.verification_mail import MailDeliveryError, MailUnavailable, send_email


logger = logging.getLogger(__name__)

RECIPIENT_ROLES = (Role.ADMIN, Role.OPERATOR)
MAX_EMAIL_ATTEMPTS = 3
CLAIM_TIMEOUT = timedelta(minutes=10)
LOCAL_TIMEZONE = ZoneInfo("Asia/Ho_Chi_Minh")
EMAIL_PATTERN = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")

EVENT_SEVERITY = {
    "GOAL_REACHED": "SUCCESS",
    "NAVIGATION_FAILED": "ERROR",
    "ROBOT_DISCONNECTED": "WARNING",
    "COLLISION_WARNING": "WARNING",
    "LOW_BATTERY": "WARNING",
    "EMERGENCY_STOP": "CRITICAL",
    "SYSTEM_INFO": "INFO",
    "ROOM_RECOGNIZED": "SUCCESS",
    "ROOM_UNVERIFIED": "WARNING",
}
SEVERITY_COLOR = {
    "SUCCESS": "#15803d", "INFO": "#1d4ed8", "WARNING": "#b45309",
    "ERROR": "#b91c1c", "CRITICAL": "#991b1b",
}


ROOM_TYPES = frozenset({"ROOM_RECOGNIZED", "ROOM_UNVERIFIED"})


class ChangeFeed:
    """In-process signal that replaces polling a remote database every two seconds per browser tab."""

    def __init__(self):
        self.version = 0
        self.email_listeners = set()

    def bump(self, email=False):
        self.version += 1
        if email:
            for listener in tuple(self.email_listeners):
                listener()


changes = ChangeFeed()


def hidden_types(settings):
    return frozenset() if getattr(settings, "room_recognition_enabled", False) else ROOM_TYPES


def utc_now():
    return datetime.now(timezone.utc)


def eligible(user):
    return (user is not None and user.role in RECIPIENT_ROLES
            and user.status == UserStatus.ACTIVE and user.email_verified_at is not None
            and EMAIL_PATTERN.fullmatch(user.email) is not None)


def record_event(database, *, event_id, event_type, title, message, metadata, email_required, occurred_at=None):
    """Internal-only entry point. Callers must have authenticated the event source."""
    severity = EVENT_SEVERITY[event_type]
    with database.session() as session:
        if session.get_bind().dialect.name == "postgresql":
            transaction_locks(session, f"notification:{event_id}")
        if session.scalar(select(Notification.id).where(Notification.event_id == event_id).limit(1)):
            return 0
        recipient_filters = [
            User.role.in_(RECIPIENT_ROLES), User.status == UserStatus.ACTIVE,
            User.email_verified_at.is_not(None),
        ]
        if occurred_at is not None:
            # A retained completion must not notify users verified after it occurred.
            recipient_filters.append(User.email_verified_at <= occurred_at)
        recipients = session.scalars(select(User).where(*recipient_filters)).all()
        rows = [
            Notification(
                user_id=user.id, event_id=event_id, type=event_type, severity=severity,
                title=title, message=message, recipient_email=user.email,
                event_metadata=metadata, email_status="PENDING" if email_required else "NOT_REQUIRED",
                created_at=utc_now(),
            )
            for user in recipients if eligible(user)
        ]
        session.add_all(rows)
        session.commit()
    if rows:
        changes.bump(email=email_required)
    return len(rows)


def record_goal_reached(database, robot_name, completion):
    """Called only for the authenticated, successful Nav2 Action Result contract."""
    start = completion.startedAt
    end = completion.completedAt
    if isinstance(start, str):
        start = datetime.fromisoformat(start)
    if isinstance(end, str):
        end = datetime.fromisoformat(end)
    if start.tzinfo is None or end.tzinfo is None or end < start:
        raise ValueError("Invalid navigation completion timestamps.")
    goal = {"x": completion.goal.x, "y": completion.goal.y, "yaw": completion.goal.yaw}
    title = "Robot đã đến mục tiêu thành công"
    metadata = {
        "robot": robot_name, "goal_id": completion.goalId,
        "goal": goal, "started_at": start.astimezone(timezone.utc).isoformat(),
        "completed_at": end.astimezone(timezone.utc).isoformat(),
        "duration_seconds": (end - start).total_seconds(), "status": "SUCCEEDED",
    }
    return record_event(
        database, event_id=f"GOAL_REACHED:{completion.goalId}", event_type="GOAL_REACHED",
        title=title, message=f"Robot {robot_name} đã đến mục tiêu x={goal['x']:.2f} m, y={goal['y']:.2f} m.",
        metadata=metadata, email_required=True, occurred_at=end,
    )


def failure_text(reason):
    """Nav2 result for people; the raw reason stays in the metadata."""
    code = re.search(r"Nav2 error (\d+)", reason or "")
    return f"Nav2 báo lỗi {code[1]}" if code else "Nav2 dừng giữa chừng"


def record_goal_failed(database, robot_name, completion):
    """Called for an authenticated, aborted/failed Nav2 Action Result."""
    start = completion.startedAt
    end = completion.completedAt
    if isinstance(start, str):
        start = datetime.fromisoformat(start)
    if isinstance(end, str):
        end = datetime.fromisoformat(end)
    if start.tzinfo is None or end.tzinfo is None or end < start:
        raise ValueError("Invalid navigation completion timestamps.")
    goal = {"x": completion.goal.x, "y": completion.goal.y, "yaw": completion.goal.yaw}
    reason = getattr(completion, "reason", None) or "Aborted"
    title = "Robot không tới được mục tiêu"
    metadata = {
        "robot": robot_name, "goal_id": completion.goalId,
        "goal": goal, "started_at": start.astimezone(timezone.utc).isoformat(),
        "completed_at": end.astimezone(timezone.utc).isoformat(),
        "duration_seconds": (end - start).total_seconds(), "status": "ABORTED",
        "reason": reason,
    }
    return record_event(
        database, event_id=f"NAVIGATION_FAILED:{completion.goalId}", event_type="NAVIGATION_FAILED",
        title=title,
        message=f"Robot {robot_name} không thể tới mục tiêu x={goal['x']:.2f} m, y={goal['y']:.2f} m ({failure_text(reason)}).",
        metadata=metadata, email_required=True, occurred_at=end,
    )


RESULT_LABEL = {"uncertain": "không chắc chắn", "not_found": "không thấy biển số phòng"}


def room_notification(capture):
    """Classify a finished capture. Returns (event_type, title, message) or None."""
    if capture.status != "done" or capture.result is None:
        return None
    expected = capture.expected_room
    expected_text = f" Phòng kỳ vọng: {expected}." if expected else ""
    if capture.result == "recognized" and capture.match in ("match", "no_expected"):
        return ("ROOM_RECOGNIZED", f"Robot đã tới phòng {capture.room_id}",
                f"Nhận diện biển số phòng {capture.room_id} (độ tin cậy {capture.confidence:.0%}).{expected_text}")
    if capture.result == "recognized":
        return ("ROOM_UNVERIFIED", f"Phòng không khớp: đọc được {capture.room_id}",
                f"Ảnh tại mục tiêu cho thấy phòng {capture.room_id}, khác phòng kỳ vọng {expected}.")
    seen = f" Đọc được {capture.room_id} (độ tin cậy {capture.confidence:.0%})." if capture.room_id else ""
    return ("ROOM_UNVERIFIED", "Chưa xác nhận được phòng",
            f"Kết quả nhận diện {RESULT_LABEL[capture.result]}.{seen}{expected_text}")


def record_room_capture(database, capture, email_policy="none"):
    """Called by the recognition worker after a capture authenticated by the room-capture token."""
    classified = room_notification(capture)
    if classified is None:
        return 0
    event_type, title, message = classified
    metadata = {
        "robot": capture.robot_name, "capture_id": capture.id, "goal_id": capture.goal_id,
        "room_id": capture.room_id, "expected_room": capture.expected_room,
        "confidence": capture.confidence, "result": capture.result, "match": capture.match,
        "trigger": capture.trigger,
        "captured_at": capture.captured_at.astimezone(timezone.utc).isoformat(),
    }
    email = email_policy == "all" or (email_policy == "unverified" and event_type == "ROOM_UNVERIFIED")
    return record_event(database, event_id=f"ROOM_CAPTURE:{capture.id}", event_type=event_type,
                        title=title, message=message, metadata=metadata, email_required=email,
                        occurred_at=capture.captured_at)


STATUS_LABEL = {"SUCCEEDED": "Thành công", "ABORTED": "Không hoàn thành"}


def mail_content(notification):
    data = notification.event_metadata
    rows = []
    for label, key in (("Robot", "robot"), ("ID nhiệm vụ", "goal_id"), ("Phòng nhận diện", "room_id"),
                       ("Phòng kỳ vọng", "expected_room")):
        if data.get(key) is not None:
            rows.append((label, str(data[key])))
    if goal := data.get("goal"):
        rows.append(("Mục tiêu", f"x={goal['x']:.2f} m, y={goal['y']:.2f} m, yaw={goal['yaw']:.2f}°"))
    if data.get("confidence") is not None:
        rows.append(("Độ tin cậy", f"{float(data['confidence']):.0%}"))
    for label, key in (("Bắt đầu", "started_at"), ("Hoàn thành", "completed_at"), ("Thời điểm chụp", "captured_at")):
        if data.get(key):
            local = datetime.fromisoformat(data[key]).astimezone(LOCAL_TIMEZONE)
            rows.append((label, local.strftime("%d/%m/%Y %H:%M:%S (UTC+7)")))
    if data.get("duration_seconds") is not None:
        rows.append(("Thời gian hoàn thành", f"{data['duration_seconds']:.1f} giây"))
    if data.get("status"):
        rows.append(("Trạng thái", STATUS_LABEL.get(data["status"], str(data["status"]))))
    text_rows = "\n".join(f"{label}: {value}" for label, value in rows)
    body = f"DynamuhSim\n\n{notification.title}\n{notification.message}\n\n{text_rows}\n\nĐây là email tự động từ hệ thống DynamuhSim."
    html_rows = "".join(
        f'<tr><td style="padding:8px 12px;color:#475569">{escape(label)}</td>'
        f'<td style="padding:8px 12px;overflow-wrap:anywhere">{escape(value)}</td></tr>'
        for label, value in rows
    )
    color = SEVERITY_COLOR[notification.severity]
    html = f"""<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"></head>
<body style="margin:0;padding:16px;background:#f1f5f9;font-family:Arial,sans-serif;color:#0f172a">
<table role="presentation" width="100%" style="max-width:600px;margin:auto;background:#ffffff;border-collapse:collapse">
<tr><td style="padding:24px;background:#0f172a;color:#ffffff;font-size:22px;font-weight:bold">DynamuhSim</td></tr>
<tr><td style="padding:24px;border-top:5px solid {color}">
<h1 style="font-size:22px;line-height:1.4;color:{color};margin:0 0 16px">{escape(notification.title)}</h1>
<p style="font-size:16px;line-height:1.5">{escape(notification.message)}</p>
<table role="presentation" width="100%" style="border-collapse:collapse;background:#f8fafc">{html_rows}</table>
<p style="font-size:13px;color:#64748b;margin:24px 0 0">Đây là email tự động từ hệ thống DynamuhSim.</p>
</td></tr></table></body></html>"""
    return f"[DynamuhSim] {notification.title}", body, html


def process_pending(database, settings, limit=1):
    """Atomically claim up to ``limit`` jobs, commit, send outside the transaction, then record outcomes.

    Returns the number of claimed jobs. One batch shares its database round trips and SMTP connection."""
    now = utc_now()
    with database.session() as session:
        # If the process died after claiming, whether SMTP accepted is unknown.
        session.execute(update(Notification).where(
            Notification.email_status == "PROCESSING",
            Notification.claimed_at < now - CLAIM_TIMEOUT,
        ).values(email_status="UNKNOWN", error_message="Interrupted delivery; acceptance unknown.")
            .execution_options(synchronize_session=False))
        ready = (
            Notification.email_status == "PENDING",
            or_(Notification.next_attempt_at.is_(None), Notification.next_attempt_at <= now),
        )
        candidates = (select(Notification.id).where(*ready)
                      .order_by(Notification.created_at, Notification.id).limit(limit))
        claimed = session.scalars(update(Notification).where(
            Notification.id.in_(candidates), *ready,
        ).values(email_status="PROCESSING", claimed_at=now, retry_count=Notification.retry_count + 1)
            .returning(Notification.id).execution_options(synchronize_session=False)).all()
        jobs = session.execute(select(Notification, User).outerjoin(User, User.id == Notification.user_id).where(
            Notification.id.in_(claimed)).order_by(Notification.created_at, Notification.id)).all() if claimed else []
        session.expunge_all()
        session.commit()
    if not claimed:
        return 0

    outcomes = [deliver(settings, notification, user) for notification, user in jobs]
    if outcomes:
        table = Notification.__table__
        with database.session() as session:
            session.connection().execute(update(table).where(
                table.c.id == bindparam("job"), table.c.email_status == "PROCESSING", table.c.claimed_at == now,
            ).values(email_status=bindparam("status"), error_message=bindparam("error"), sent_at=bindparam("sent"),
                     next_attempt_at=bindparam("retry"), claimed_at=None), outcomes)
            session.commit()
        changes.bump()
    for outcome in outcomes:
        if outcome["status"] in ("FAILED", "UNKNOWN"):
            logger.warning("Notification email job %s ended with status %s.", outcome["job"], outcome["status"])
    return len(claimed)


def deliver(settings, notification, user):
    outcome = {"job": notification.id, "status": "SENT", "error": None, "sent": None, "retry": None}
    if not (eligible(user) and user.email == notification.recipient_email):
        return {**outcome, "status": "NOT_REQUIRED", "error": "Recipient is no longer eligible."}
    try:
        subject, body, html = mail_content(notification)
        send_email(settings, notification.recipient_email, subject, body, html=html)
        return {**outcome, "sent": utc_now()}
    except MailDeliveryError as failure:
        outcome.update(status=failure.status, error="Email delivery unavailable.")
        if failure.status == "PENDING":
            if notification.retry_count >= MAX_EMAIL_ATTEMPTS:
                outcome["status"] = "FAILED"
            else:
                outcome["retry"] = utc_now() + timedelta(seconds=60 * 2 ** (notification.retry_count - 1))
        return outcome
    except MailUnavailable:
        return {**outcome, "status": "FAILED", "error": "Email configuration unavailable."}
    except Exception:
        return {**outcome, "status": "UNKNOWN", "error": "Email delivery interrupted; acceptance unknown."}
