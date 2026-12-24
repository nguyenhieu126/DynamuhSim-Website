"""Real, database-backed cookie authentication. No DEMO authentication bypass."""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocketException
from pydantic import BaseModel, ConfigDict, SecretStr, computed_field, Field
from sqlalchemy import and_, func, insert, literal, or_, select, true, update
from sqlalchemy.orm import aliased
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import HTTPConnection

from app.core.permissions import Permission, permissions_for, permits
from app.db.database import DatabaseConfigurationError
from app.db.transactions import transaction_locks
from app.db.models import AuthAuditLog, AuthSession, AuditOutcome, Role, User, UserStatus

COOKIE = "pbl6_session"
# Sign-in is required again only after sign-out or this long without using the website.
IDLE_TTL = timedelta(hours=48)
REMEMBER_TTL = timedelta(days=30)
RENEW_EVERY = timedelta(hours=1)  # bounds database writes from the /me poll
HASHER = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)
# Missing accounts still perform password verification; never manufacture a user.
DUMMY_HASH = HASHER.hash(secrets.token_urlsafe(32))
router = APIRouter(prefix="/api/auth", tags=["authentication"])


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    email: str
    password: SecretStr
    remember: bool = False


class CurrentUser(BaseModel):
    id: UUID
    email: str
    full_name: str
    role: Role

    @computed_field
    @property
    def permissions(self) -> list[Permission]:
        return permissions_for(self.role)


class NativeSessionResponse(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    user: CurrentUser
    session_token: str = Field(repr=False)
    expires_at: datetime


def public_user(user: User) -> CurrentUser:
    return CurrentUser(id=user.id, email=user.email, full_name=user.full_name, role=user.role)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def native_client(connection: HTTPConnection) -> bool:
    # Non-browser transport only: never use this opt-in to bypass cookie CSRF.
    # Browsers send Origin on cross-origin writes and cannot add this custom
    # header with a simple/no-cors request. Existing CORS remains unchanged.
    return (connection.headers.get("x-pbl6-client") == "native"
            and "origin" not in connection.headers and not connection.cookies.get(COOKIE))


def provided_token(connection: HTTPConnection) -> str | None:
    if native_client(connection):
        scheme, _, token = connection.headers.get("authorization", "").partition(" ")
        return token if scheme.lower() == "bearer" and len(token) == 43 else None
    return connection.cookies.get(COOKIE)


def check_origin(request: HTTPConnection):
    if native_client(request):
        return
    if request.headers.get("origin") not in request.app.state.settings.cors_origins:
        raise HTTPException(403, "Untrusted or missing request origin.")


def reject(connection: HTTPConnection, status: int, detail: str):
    if connection.scope["type"] == "websocket":
        raise WebSocketException(code=1013 if status == 503 else 1008)
    raise HTTPException(status, detail)


def session_token(connection: HTTPConnection) -> str:
    token = provided_token(connection)
    if not token or len(token) != 43:
        reject(connection, 401, "Sign in is required.")
    return token


def session_user(connection: HTTPConnection, session, token: str) -> CurrentUser:
    # Always read current account/session state; never cache authorization decisions.
    row = session.execute(select(User, AuthSession).join(AuthSession, AuthSession.user_id == User.id).where(
        AuthSession.token_hash == digest(token), AuthSession.revoked_at.is_(None),
        AuthSession.expires_at > datetime.now(timezone.utc),
        User.status == UserStatus.ACTIVE, User.email_verified_at.is_not(None),
    )).first()
    if row is None:
        reject(connection, 401, "Your session has expired or is no longer valid.")
    connection.state.auth_session_id = row[1].id
    connection.state.auth_session_expires_at = row[1].expires_at
    return public_user(row[0])


def require_user(connection: HTTPConnection) -> CurrentUser:
    token = session_token(connection)
    try:
        with connection.app.state.database.read_session() as session:
            return session_user(connection, session, token)
    except (SQLAlchemyError, DatabaseConfigurationError):
        reject(connection, 503, "Authentication service is unavailable. Please retry.")


def require_settings_writer(request: Request, user: CurrentUser = Depends(require_user)):
    check_origin(request)
    if not permits(user.role, Permission.EDIT_SETTINGS):
        raise HTTPException(403, "This account cannot modify system settings.")
    return user


def set_session_cookie(request: Request, response: Response, token: str, ttl: int):
    response.set_cookie(COOKIE, token, httponly=True, secure=request.app.state.settings.auth_cookie_secure,
                        samesite="lax", path="/", max_age=ttl)


@router.post("/login", response_model=CurrentUser | NativeSessionResponse)
def login(payload: LoginRequest, request: Request, response: Response):
    check_origin(request)
    email = payload.email.strip().lower()
    password = payload.password.get_secret_value()
    if not 3 <= len(email) <= 254 or not 1 <= len(password) <= 128:
        raise HTTPException(401, "Email or password is incorrect, or the account is unavailable.")
    now = datetime.now(timezone.utc)
    ip = request.client.host[:45] if request.client else "unknown"
    try:
        with request.app.state.database.session() as session, session.begin():
            transaction_locks(session, "login:" + ip, "login-email:" + email)
            login_key = digest(email)
            # One statement reads the locked account and both budgets. An anchor row
            # preserves unknown-email limits even when the account CTE is empty.
            account = select(User).where(User.email == email).with_for_update().cte("login_account")
            candidate = aliased(User, account)
            email_condition = and_(AuthAuditLog.context["login_key"].as_string() == login_key,
                or_(candidate.password_changed_at.is_(None), AuthAuditLog.created_at > candidate.password_changed_at))
            limits = select(
                func.count().filter(AuthAuditLog.ip_address == ip).label("ip_attempts"),
                func.count().filter(email_condition).label("user_attempts"),
            ).where(AuthAuditLog.event == "login", AuthAuditLog.outcome == AuditOutcome.FAILURE,
                    AuthAuditLog.created_at > now - timedelta(minutes=15)).correlate(candidate).lateral("login_limits")
            anchor = select(literal(1).label("anchor")).subquery()
            user, ip_attempts, user_attempts = session.execute(select(
                candidate, limits.c.ip_attempts, limits.c.user_attempts,
            ).select_from(anchor).outerjoin(candidate, true()).join(limits, true())).one()
            if ip_attempts >= 100 or user_attempts >= 5:
                raise HTTPException(429, "Too many sign-in attempts. Try again in 15 minutes.", headers={"Retry-After": "900"})
            try:
                valid = HASHER.verify(user.password_hash if user else DUMMY_HASH, password)
            except (VerificationError, InvalidHashError):
                valid = False
            allowed = bool(user and valid and user.status == UserStatus.ACTIVE and user.email_verified_at)
            log = insert(AuthAuditLog).values(id=uuid4(), user_id=user.id if user else None,
                event="login", outcome=AuditOutcome.SUCCESS if allowed else AuditOutcome.FAILURE,
                ip_address=ip, context={"login_key": login_key})
            if allowed:
                token = secrets.token_urlsafe(32)
                ttl = int((REMEMBER_TTL if payload.remember else IDLE_TTL).total_seconds())
                new_session = insert(AuthSession).values(id=uuid4(), user_id=user.id,
                    token_hash=digest(token), expires_at=now + timedelta(seconds=ttl),
                    ip_address=ip, user_agent=request.headers.get("user-agent", "")[:512]).cte("new_session")
                values = {"last_login_at": now}
                if HASHER.check_needs_rehash(user.password_hash):
                    values["password_hash"] = HASHER.hash(password)
                # Persist the session, audit and last-login together, with one DB exchange.
                statement = update(User).where(User.id == user.id).values(**values).add_cte(
                    log.cte("login_audit"), new_session)
                old = provided_token(request)
                if old and len(old) == 43:
                    statement = statement.add_cte(update(AuthSession).where(
                        AuthSession.token_hash == digest(old), AuthSession.revoked_at.is_(None)
                    ).values(revoked_at=now).cte("rotate_session"))
                session.execute(statement.execution_options(synchronize_session=False))
                result = public_user(user)
            else:
                session.execute(log)
        # Failure audit is committed before returning the generic error.
        if not allowed:
            raise HTTPException(401, "Email or password is incorrect, or the account is unavailable.")
        if native_client(request):
            # Same opaque session/expiry/revocation as the website; no new table,
            # JWT or refresh-token lifecycle. Native clients store this securely.
            return NativeSessionResponse(user=result, session_token=token,
                                         expires_at=now + timedelta(seconds=ttl))
        set_session_cookie(request, response, token, ttl)
        return result
    except (SQLAlchemyError, DatabaseConfigurationError):
        raise HTTPException(503, "Authentication service is unavailable. Please retry.") from None


@router.get("/me", response_model=CurrentUser)
def me(request: Request, response: Response, user: CurrentUser = Depends(require_user)):
    """Current account. The open website polls this, which slides the idle expiry forward."""
    now = datetime.now(timezone.utc)
    if request.state.auth_session_expires_at - now >= IDLE_TTL - RENEW_EVERY:
        return user
    try:
        with request.app.state.database.session() as session, session.begin():
            # Conditions repeated here so a concurrent sign-out/revocation always wins.
            renewed = session.execute(update(AuthSession).where(
                AuthSession.id == request.state.auth_session_id, AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > now,
            ).values(expires_at=now + IDLE_TTL, last_seen_at=now)).rowcount
    except (SQLAlchemyError, DatabaseConfigurationError):
        return user  # Still a valid session; the next poll retries the renewal.
    if renewed and not native_client(request):
        set_session_cookie(request, response, session_token(request), int(IDLE_TTL.total_seconds()))
    return user


@router.post("/logout", status_code=204)
def logout(request: Request):
    check_origin(request)
    token = provided_token(request)
    if token:
        try:
            with request.app.state.database.session() as session, session.begin():
                existing = session.scalar(select(AuthSession).where(AuthSession.token_hash == digest(token)))
                if existing and existing.revoked_at is None:
                    control = getattr(request.app.state, "control", None)
                    if control is not None:
                        try:
                            control.release_auth_session(existing.id)
                        except Exception:
                            # Session revocation must proceed even if hardware is unreachable.
                            # This is not a physical STOP acknowledgment; downstream watchdog remains active.
                            import logging
                            logging.getLogger(__name__).warning("Operator release unavailable during logout; hardware STOP unconfirmed.")
                    existing.revoked_at = datetime.now(timezone.utc)
                    session.add(AuthAuditLog(user_id=existing.user_id, event="logout", outcome=AuditOutcome.SUCCESS, context={}))
        except (SQLAlchemyError, DatabaseConfigurationError):
            raise HTTPException(503, "Sign out could not be completed. Please retry.") from None
    response = Response(status_code=204)
    if not native_client(request):
        response.delete_cookie(COOKIE, path="/", httponly=True, secure=request.app.state.settings.auth_cookie_secure, samesite="lax")
    return response
