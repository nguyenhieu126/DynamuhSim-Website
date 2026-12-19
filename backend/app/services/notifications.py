"""Persist trusted robot events separately from the email delivery worker."""
from datetime import datetime, timedelta, timezone
from html import escape
import logging
import re
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select, update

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
}
SEVERITY_COLOR = {
    "SUCCESS": "#15803d", "INFO": "#1d4ed8", "WARNING": "#b45309",
    "ERROR": "#b91c1c", "CRITICAL": "#991b1b",
}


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


def mail_content(notification):
    data = notification.event_metadata
    rows = []
    for label, key in (("Robot", "robot"), ("ID nhiệm vụ", "goal_id")):
        if data.get(key) is not None:
            rows.append((label, str(data[key])))
    if goal := data.get("goal"):
        rows.append(("Mục tiêu", f"x={goal['x']:.2f} m, y={goal['y']:.2f} m, yaw={goal['yaw']:.2f}°"))
    for label, key in (("Bắt đầu", "started_at"), ("Hoàn thành", "completed_at")):
        if data.get(key):
            local = datetime.fromisoformat(data[key]).astimezone(LOCAL_TIMEZONE)
            rows.append((label, local.strftime("%d/%m/%Y %H:%M:%S (UTC+7)")))
    if data.get("duration_seconds") is not None:
        rows.append(("Thời gian hoàn thành", f"{data['duration_seconds']:.1f} giây"))
    if data.get("status"):
        rows.append(("Trạng thái", str(data["status"])))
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


def process_pending(database, settings):
    """Atomically claim one job, commit, send outside the transaction, then record outcome."""
    now = utc_now()
    with database.session() as session:
        # If the process died after claiming, whether SMTP accepted is unknown.
        session.execute(update(Notification).where(
            Notification.email_status == "PROCESSING",
            Notification.claimed_at < now - CLAIM_TIMEOUT,
        ).values(email_status="UNKNOWN", error_message="Interrupted delivery; acceptance unknown."))
        ready = (
            Notification.email_status == "PENDING",
            or_(Notification.next_attempt_at.is_(None), Notification.next_attempt_at <= now),
        )
        candidate = (select(Notification.id).where(*ready)
                     .order_by(Notification.created_at, Notification.id).limit(1).scalar_subquery())
        claimed_id = session.scalar(update(Notification).where(
            Notification.id == candidate, *ready,
        ).values(email_status="PROCESSING", claimed_at=now,
                 retry_count=Notification.retry_count + 1).returning(Notification.id))
        session.commit()
        if claimed_id is None:
            return False
        notification = session.get(Notification, claimed_id)
        if notification is None:
            return True
        user = session.get(User, notification.user_id)
        allowed = eligible(user) and user.email == notification.recipient_email

    error = None
    next_attempt = None
    sent_at = None
    if not allowed:
        status = "NOT_REQUIRED"
        error = "Recipient is no longer eligible."
    else:
        try:
            subject, body, html = mail_content(notification)
            send_email(settings, notification.recipient_email, subject, body, html=html)
            status = "SENT"
            sent_at = utc_now()
        except MailDeliveryError as failure:
            status = failure.status
            error = "Email delivery unavailable."
            if status == "PENDING":
                if notification.retry_count >= MAX_EMAIL_ATTEMPTS:
                    status = "FAILED"
                else:
                    next_attempt = utc_now() + timedelta(seconds=60 * 2 ** (notification.retry_count - 1))
        except MailUnavailable:
            status, error = "FAILED", "Email configuration unavailable."
        except Exception:
            status, error = "UNKNOWN", "Email delivery interrupted; acceptance unknown."

    with database.session() as session:
        session.execute(update(Notification).where(
            Notification.id == claimed_id, Notification.email_status == "PROCESSING",
            Notification.claimed_at == now,
        ).values(email_status=status, error_message=error, sent_at=sent_at,
                 next_attempt_at=next_attempt, claimed_at=None))
        session.commit()
    if status in ("FAILED", "UNKNOWN"):
        logger.warning("Notification email job %s ended with status %s.", claimed_id, status)
    return True
