"""Database-backed user administration. Every endpoint requires a live ADMIN session."""
from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import JSON, cast, func, insert, literal, or_, select, true, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import aliased

from app.api.auth import CurrentUser, HASHER, check_origin, require_user, session_token, session_user
from app.api.password_reset import public_origin
from app.api.registration import RegisterRequest, delivery_limit, ip_address, issue, registration_details
from app.core.permissions import Permission, permits
from app.db.database import DatabaseConfigurationError
from app.db.models import AuthAuditLog, AuthSession, AuditOutcome, Role, User, UserStatus
from app.db.transactions import transaction_locks
from app.services.verification_mail import MailUnavailable, require_mail_configuration

router = APIRouter(prefix="/api/admin/users", tags=["user administration"])


class UserRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    full_name: str
    email: str
    role: Role
    status: UserStatus
    email_verified_at: datetime | None
    last_login_at: datetime | None
    created_at: datetime
    updated_at: datetime


class UserSummary(BaseModel):
    total: int
    active: int
    pending: int
    disabled: int


class UserList(BaseModel):
    items: list[UserRecord]
    total: int
    page: int
    page_size: int
    summary: UserSummary


class CreateUser(RegisterRequest):
    role: Role = Role.VIEWER


class CreatedUser(BaseModel):
    user: UserRecord
    delivery_status: str = "queued"


class EditUser(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    full_name: str = Field(min_length=1, max_length=255)
    role: Role


class SetUserEnabled(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    enabled: bool = Field(strict=True)


def require_admin(user: CurrentUser = Depends(require_user)):
    if not permits(user.role, Permission.MANAGE_USERS):
        raise HTTPException(403, "Administrator access is required.")
    return user


def unavailable():
    raise HTTPException(503, "User management is unavailable. Please retry.") from None


def admin_read_session(request: Request):
    # Share one short-lived connection/transaction for authorization and the read.
    # Each request still checks the live role, verification and session revocation.
    token = session_token(request)
    try:
        with request.app.state.database.session() as session:
            require_admin(session_user(request, session, token))
            yield session
    except (SQLAlchemyError, DatabaseConfigurationError):
        unavailable()


def mutation_actor_statement(request, actor):
    # Recheck after the shared mutation lock, inside the transaction doing the write.
    return select(User).join(AuthSession, AuthSession.user_id == User.id).where(
        User.id == actor.id, User.role == Role.ADMIN, User.status == UserStatus.ACTIVE,
        User.email_verified_at.is_not(None), AuthSession.id == request.state.auth_session_id,
        AuthSession.revoked_at.is_(None), AuthSession.expires_at > datetime.now(timezone.utc),
    ).with_for_update(of=User)


def mutation_actor(session, request, actor):
    if session.scalar(mutation_actor_statement(request, actor)) is None:
        raise HTTPException(403, "Your administrator session is no longer valid. Sign in again.")


def audit(session, request, actor, target, event, context):
    session.add(AuthAuditLog(user_id=actor.id, target_user_id=target.id, event=event,
        outcome=AuditOutcome.SUCCESS, ip_address=ip_address(request), context=context))


@router.get("", response_model=UserList)
def list_users(request: Request, session=Depends(admin_read_session),
               q: str = Query(default="", max_length=254), role: Role | None = None,
               status: UserStatus | None = None, page: int = Query(default=1, ge=1, le=1000000),
               page_size: int = Query(default=10, ge=1, le=100)):
    try:
        # One statement keeps totals and rows consistent, including an empty/last page.
        fields = [getattr(User, name) for name in UserRecord.model_fields]
        matching = select(*fields)
        if q.strip():
            matching = matching.where(or_(User.full_name.icontains(q.strip(), autoescape=True),
                                          User.email.icontains(q.strip(), autoescape=True)))
        if role is not None:
            matching = matching.where(User.role == role)
        if status is not None:
            matching = matching.where(User.status == status)
        filtered = matching.cte("matching_users")
        rows = select(filtered).order_by(filtered.c.created_at.desc(), filtered.c.id).offset(
            (page - 1) * page_size).limit(page_size).cte("user_page")
        items = select(func.coalesce(func.json_agg(aggregate_order_by(func.row_to_json(rows.table_valued()), rows.c.created_at.desc(), rows.c.id)),
                                     cast(literal("[]"), JSON))).scalar_subquery()
        statement = select(
            func.count().label("total"),
            func.count().filter(User.status == UserStatus.ACTIVE).label("active"),
            func.count().filter(User.status == UserStatus.PENDING).label("pending"),
            func.count().filter(User.status == UserStatus.DISABLED).label("disabled"),
            select(func.count()).select_from(filtered).scalar_subquery().label("matched"),
            items.label("items"),
        ).select_from(User)
        data = session.execute(statement).mappings().one()
        return UserList(items=data["items"], total=data["matched"], page=page, page_size=page_size,
            summary=UserSummary(**{name: data[name] for name in UserSummary.model_fields}))
    except (SQLAlchemyError, DatabaseConfigurationError):
        unavailable()


@router.get("/{user_id}", response_model=UserRecord)
def user_details(user_id: UUID, session=Depends(admin_read_session)):
    try:
        user = session.get(User, user_id)
        if user is None:
            raise HTTPException(404, "User not found.")
        return UserRecord.model_validate(user)
    except (SQLAlchemyError, DatabaseConfigurationError):
        unavailable()


@router.post("", status_code=201, response_model=CreatedUser)
def create_user(payload: CreateUser, request: Request, background: BackgroundTasks,
                actor: CurrentUser = Depends(require_admin)):
    check_origin(request)
    email, name, password = registration_details(payload)
    try:
        require_mail_configuration(request.app.state.settings)
        origin = public_origin(request.app.state.settings)
        with request.app.state.database.session() as session, session.begin():
            transaction_locks(session, "admin-user-management", "registration-ip:" + ip_address(request),
                              "registration-email:" + email)
            mutation_actor(session, request, actor)
            now = datetime.now(timezone.utc)
            existing = delivery_limit(session, request, None, now, email=email)
            if existing is not None:
                raise HTTPException(409, "An account with this email already exists.")
            user = User(email=email, full_name=name, password_hash=HASHER.hash(password),
                        role=payload.role, status=UserStatus.PENDING)
            session.add(user)
            session.flush()
            issue(session, request, user, now, background, verification_origin=origin)
            audit(session, request, actor, user, "admin_create_user", {"role": user.role.value})
            result = UserRecord.model_validate(user)
        return {"user": result, "delivery_status": "queued"}
    except IntegrityError:
        raise HTTPException(409, "An account with this email already exists.") from None
    except MailUnavailable:
        raise HTTPException(503, "Verification email is unavailable. Please retry.") from None
    except (SQLAlchemyError, DatabaseConfigurationError):
        unavailable()


def edit_account(user_id, request, actor, *, changes=None, enabled=None):
    try:
        with request.app.state.database.session() as session, session.begin():
            transaction_locks(session, "admin-user-management")
            # Lock/recheck the actor, lock the target and count active Admins in
            # one exchange. An anchor row keeps actor errors distinct from 404.
            authorized = mutation_actor_statement(request, actor).with_only_columns(User.id).cte("editing_admin")
            target = aliased(User, select(User).where(User.id == user_id).with_for_update().cte("editing_user"))
            active_admins = select(func.count()).select_from(User).where(
                User.role == Role.ADMIN, User.status == UserStatus.ACTIVE,
                User.email_verified_at.is_not(None)).scalar_subquery()
            user, actor_id, admin_count = session.execute(select(target,
                select(authorized.c.id).scalar_subquery(), active_admins,
            ).select_from(select(literal(1)).subquery()).outerjoin(target, true())).one()
            if actor_id is None:
                raise HTTPException(403, "Your administrator session is no longer valid. Sign in again.")
            if user is None:
                raise HTTPException(404, "User not found.")
            role = changes.role if changes else user.role
            status = (UserStatus.ACTIVE if user.email_verified_at else UserStatus.PENDING) if enabled else UserStatus.DISABLED
            if enabled is None:
                status = user.status
            loses_admin = role != Role.ADMIN or status != UserStatus.ACTIVE
            if user.id == actor.id and loses_admin:
                raise HTTPException(409, "You cannot disable your own account or remove your Admin role.")
            if user.role == Role.ADMIN and user.status == UserStatus.ACTIVE and loses_admin:
                if admin_count <= 1:
                    raise HTTPException(409, "At least one active Administrator is required.")
            before = {"role": user.role.value, "status": user.status.value}
            revoke = role != user.role or status != user.status
            values = {"role": role, "status": status}
            if changes:
                values["full_name"] = changes.full_name.strip()
            # Commit account, session revocation and audit atomically in one exchange.
            log = insert(AuthAuditLog).values(id=uuid4(), user_id=actor.id, target_user_id=user.id,
                event="admin_update_user" if changes else "admin_set_user_status",
                outcome=AuditOutcome.SUCCESS, ip_address=ip_address(request),
                context={"before": before, "after": {"role": role.value, "status": status.value}}).cte("account_audit")
            statement = update(User).where(User.id == user.id).values(**values).returning(
                *(getattr(User, name) for name in UserRecord.model_fields)).add_cte(log)
            if revoke:
                statement = statement.add_cte(update(AuthSession).where(AuthSession.user_id == user.id,
                    AuthSession.revoked_at.is_(None)).values(revoked_at=datetime.now(timezone.utc)).cte("revoked_sessions"))
            result = UserRecord.model_validate(session.execute(
                statement.execution_options(synchronize_session=False)).mappings().one())
        if revoke:
            try:
                request.app.state.control.release_user(user_id)
            except Exception:
                # Local leases are already revoked; physical stop remains unconfirmed.
                pass
        return result
    except (SQLAlchemyError, DatabaseConfigurationError):
        unavailable()


@router.post("/{user_id}", response_model=UserRecord)
def edit_user(user_id: UUID, payload: EditUser, request: Request, actor: CurrentUser = Depends(require_admin)):
    check_origin(request)
    if not payload.full_name.strip():
        raise HTTPException(422, "Enter a full name.")
    return edit_account(user_id, request, actor, changes=payload)


@router.post("/{user_id}/status", response_model=UserRecord)
def set_user_status(user_id: UUID, payload: SetUserEnabled, request: Request, actor: CurrentUser = Depends(require_admin)):
    check_origin(request)
    return edit_account(user_id, request, actor, enabled=payload.enabled)
