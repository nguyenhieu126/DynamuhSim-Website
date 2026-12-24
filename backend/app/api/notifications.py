"""Account-scoped notification history and read acknowledgements."""
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError

from app.api.auth import CurrentUser, check_origin, require_user
from app.db.database import DatabaseConfigurationError
from app.db.models import Notification
from app.services.notifications import changes, hidden_types

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


class NotificationItem(BaseModel):
    id: UUID
    event_id: str
    type: str
    severity: str
    title: str
    message: str
    email_status: str
    is_read: bool
    created_at: datetime
    read_at: datetime | None
    metadata: dict


class NotificationPage(BaseModel):
    user_id: UUID
    items: list[NotificationItem]
    total: int
    unread_count: int
    as_of: datetime


class UnreadCount(BaseModel):
    user_id: UUID
    unread_count: int
    as_of: datetime


def public_item(row: Notification) -> NotificationItem:
    return NotificationItem(id=row.id, event_id=row.event_id, type=row.type,
                            severity=row.severity, title=row.title, message=row.message,
                            email_status=row.email_status, is_read=row.is_read,
                            created_at=row.created_at, read_at=row.read_at,
                            metadata=row.event_metadata)


def visible(user_id: UUID, hidden: frozenset[str]) -> list:
    """Rows of removed features stay stored, but no longer show up or count as unread."""
    filters = [Notification.user_id == user_id]
    if hidden:
        filters.append(Notification.type.not_in(hidden))
    return filters


def unread_count(session, user_id: UUID, hidden: frozenset[str] = frozenset()) -> int:
    return session.scalar(select(func.count()).select_from(Notification).where(
        *visible(user_id, hidden), Notification.is_read.is_(False)))


def notification_page(database, user_id: UUID, *, limit: int = 10, offset: int = 0,
                      type: str | None = None, severity: str | None = None,
                      email_status: str | None = None, is_read: bool | None = None,
                      since: datetime | None = None, until: datetime | None = None,
                      hidden_types: frozenset[str] = frozenset()) -> NotificationPage:
    as_of = datetime.now(timezone.utc)
    filters = visible(user_id, hidden_types)
    for column, value in ((Notification.type, type), (Notification.severity, severity),
                          (Notification.email_status, email_status), (Notification.is_read, is_read)):
        if value is not None:
            filters.append(column == value)
    if since is not None:
        filters.append(Notification.created_at >= since)
    if until is not None:
        filters.append(Notification.created_at <= until)
    with database.read_session() as session:
        rows = session.scalars(select(Notification).where(*filters).order_by(
            Notification.created_at.desc(), Notification.id.desc()).offset(offset).limit(limit)).all()
        total = session.scalar(select(func.count()).select_from(Notification).where(*filters))
        return NotificationPage(user_id=user_id, items=[public_item(row) for row in rows], total=total,
                                unread_count=unread_count(session, user_id, hidden_types), as_of=as_of)


@router.get("", response_model=NotificationPage)
def list_notifications(request: Request, user: CurrentUser = Depends(require_user),
                       limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
                       type: str | None = None, severity: str | None = None,
                       email_status: str | None = None, is_read: bool | None = None,
                       since: datetime | None = None, until: datetime | None = None):
    try:
        return notification_page(request.app.state.database, user.id, limit=limit, offset=offset,
                                 type=type, severity=severity, email_status=email_status,
                                 is_read=is_read, since=since, until=until,
                                 hidden_types=hidden_types(request.app.state.settings))
    except (SQLAlchemyError, DatabaseConfigurationError):
        raise HTTPException(503, "Notification history unavailable.") from None


@router.get("/unread-count", response_model=UnreadCount)
def get_unread_count(request: Request, user: CurrentUser = Depends(require_user)):
    try:
        with request.app.state.database.session() as session:
            return UnreadCount(user_id=user.id, unread_count=unread_count(
                session, user.id, hidden_types(request.app.state.settings)), as_of=datetime.now(timezone.utc))
    except (SQLAlchemyError, DatabaseConfigurationError):
        raise HTTPException(503, "Notification history unavailable.") from None


def mark_read(request: Request, user_id: UUID, notification_id: UUID | None = None,
              expected_user_id: UUID | None = None):
    check_origin(request)
    if expected_user_id is not None and expected_user_id != user_id:
        raise HTTPException(409, "Account changed; refresh your session.")
    try:
        with request.app.state.database.session() as session:
            filters = [Notification.user_id == user_id]
            if notification_id is not None:
                filters.append(Notification.id == notification_id)
                if session.scalar(select(Notification.id).where(*filters)) is None:
                    raise HTTPException(404, "Notification not found.")
            session.execute(update(Notification).where(*filters, Notification.is_read.is_(False))
                            .values(is_read=True, read_at=datetime.now(timezone.utc)))
            session.commit()
            changes.bump()
            return UnreadCount(user_id=user_id, unread_count=unread_count(
                session, user_id, hidden_types(request.app.state.settings)), as_of=datetime.now(timezone.utc))
    except (SQLAlchemyError, DatabaseConfigurationError):
        raise HTTPException(503, "Notification history unavailable.") from None


@router.post("/read-all", response_model=UnreadCount)
def read_all(request: Request, user: CurrentUser = Depends(require_user),
             expected_user_id: UUID | None = None):
    return mark_read(request, user.id, expected_user_id=expected_user_id)


@router.get("/{notification_id}", response_model=NotificationItem)
def get_notification(notification_id: UUID, request: Request, user: CurrentUser = Depends(require_user)):
    try:
        with request.app.state.database.session() as session:
            row = session.scalar(select(Notification).where(Notification.id == notification_id,
                                                            Notification.user_id == user.id))
            if row is None:
                raise HTTPException(404, "Notification not found.")
            return public_item(row)
    except (SQLAlchemyError, DatabaseConfigurationError):
        raise HTTPException(503, "Notification history unavailable.") from None


@router.post("/{notification_id}/read", response_model=UnreadCount)
def read_notification(notification_id: UUID, request: Request, user: CurrentUser = Depends(require_user),
                      expected_user_id: UUID | None = None):
    return mark_read(request, user.id, notification_id, expected_user_id)
