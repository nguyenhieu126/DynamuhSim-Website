"""Single-use password recovery links. No raw tokens in DB, responses or server URLs."""
import hmac
import ipaddress
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, SecretStr
from sqlalchemy import func, insert, select, update
from sqlalchemy.exc import SQLAlchemyError

from app.api.auth import COOKIE, HASHER, check_origin, digest
from app.api.registration import ip_address
from app.core.config import PRIVATE_NETWORKS
from app.db.database import DatabaseConfigurationError
from app.db.transactions import transaction_locks
from app.db.models import AuthAuditLog, AuthChallenge, AuthSession, AuditOutcome, ChallengePurpose, User, UserStatus
from app.services.verification_mail import MailUnavailable, require_mail_configuration, send_password_reset_email

router = APIRouter(prefix="/api/auth", tags=["authentication"])
logger = logging.getLogger(__name__)
MESSAGE = {"message": "If the account is eligible, password reset instructions will be emailed."}


class RecoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    email: str


class ResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    challenge_id: UUID
    token: SecretStr
    password: SecretStr


def local_host(host):
    """Loopback or a private-network IP literal: the same LAN where the website itself runs over HTTP."""
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or any(address in ipaddress.ip_network(network) for network in PRIVATE_NETWORKS
                                      if ipaddress.ip_network(network).version == address.version)


def public_origin(settings):
    # Never build password reset links from attacker-controlled Host/forwarding headers.
    url = urlsplit(settings.public_web_url)
    if (not url.hostname or url.username or url.password or url.query or url.fragment
            or url.path not in {"", "/"} or url.scheme not in {"https", "http"}
            or (url.scheme == "http" and not local_host(url.hostname))):
        raise MailUnavailable("Invalid public web origin.")
    return settings.public_web_url.rstrip("/")


def deliver_reset(app, user_id, email, challenge_id, link):
    # Run after the response to avoid disclosing account existence through SMTP latency.
    # Request audit/cooldown is already committed, including when delivery fails.
    try:
        send_password_reset_email(app.state.settings, email, link)
        outcome = AuditOutcome.SUCCESS
    except MailUnavailable:
        logger.warning("Password reset email unavailable; check Brevo SMTP and verified sender.")
        outcome = AuditOutcome.FAILURE
    try:
        with app.state.database.session() as session, session.begin():
            if outcome == AuditOutcome.FAILURE:
                session.execute(update(AuthChallenge).where(AuthChallenge.id == challenge_id,
                    AuthChallenge.consumed_at.is_(None)).values(consumed_at=datetime.now(timezone.utc)))
            session.add(AuthAuditLog(user_id=user_id, event="password_reset_delivery", outcome=outcome, context={}))
    except (SQLAlchemyError, DatabaseConfigurationError):
        logger.warning("Password reset delivery audit unavailable.")


@router.post("/forgot-password")
def forgot_password(payload: RecoveryRequest, request: Request, background: BackgroundTasks):
    check_origin(request)
    email = payload.email.strip().lower()
    if len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise HTTPException(422, "Enter a valid email address.")
    try:
        settings = request.app.state.settings
        require_mail_configuration(settings)
        origin = public_origin(settings)
        with request.app.state.database.session() as session, session.begin():
            transaction_locks(session, "recovery-ip:" + ip_address(request), "recovery-email:" + email)
            now = datetime.now(timezone.utc)
            key = digest(email)
            email_match = AuthAuditLog.context["recovery_key"].as_string() == key
            count_ip, count_email, latest = session.execute(select(
                func.count().filter(AuthAuditLog.ip_address == ip_address(request)),
                func.count().filter(email_match), func.max(AuthAuditLog.created_at).filter(email_match),
            ).where(AuthAuditLog.event == "forgot_password",
                    AuthAuditLog.created_at > now - timedelta(hours=1))).one()
            # Apply identical limits for known/unknown, pending/disabled email addresses.
            if count_ip >= 20 or count_email >= 5 or (latest and (now - latest).total_seconds() < 60):
                raise HTTPException(429, "Please wait before trying again.", headers={"Retry-After": "60"})
            user = session.scalar(select(User).where(User.email == email).with_for_update())
            statement = insert(AuthAuditLog).values(id=uuid4(), event="forgot_password", outcome=AuditOutcome.SUCCESS,
                ip_address=ip_address(request), context={"recovery_key": key})
            if user and user.status == UserStatus.ACTIVE and user.email_verified_at:
                token = secrets.token_urlsafe(32)
                previous = update(AuthChallenge).where(AuthChallenge.user_id == user.id,
                    AuthChallenge.purpose == ChallengePurpose.RESET_PASSWORD,
                    AuthChallenge.consumed_at.is_(None)).values(consumed_at=now).cte("consume_previous")
                challenge_id = uuid4()
                challenge = insert(AuthChallenge).values(id=challenge_id, user_id=user.id, destination_email=email,
                    purpose=ChallengePurpose.RESET_PASSWORD, secret_hash=digest(token), attempts=0, max_attempts=5,
                    created_at=now, expires_at=now + timedelta(minutes=15)).cte("reset_challenge")
                statement = statement.add_cte(previous, challenge)
                # Fragments are not sent to HTTP servers, proxy access logs or Referer headers.
                link = origin + "/reset-password#" + urlencode({"challenge_id": str(challenge_id), "token": token})
                background.add_task(deliver_reset, request.app, user.id, email, challenge_id, link)
            session.execute(statement)
        return MESSAGE
    except (MailUnavailable, SQLAlchemyError, DatabaseConfigurationError):
        raise HTTPException(503, "Password recovery is unavailable. Please retry.") from None


@router.post("/reset-password")
def reset_password(payload: ResetRequest, request: Request, response: Response):
    check_origin(request)
    token = payload.token.get_secret_value()
    password = payload.password.get_secret_value()
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise HTTPException(400, "Reset link is invalid or expired.")
    if not 8 <= len(password) <= 128 or not all(re.search(rule, password) for rule in [r"[a-z]", r"[A-Z]", r"[0-9]", r"[^a-zA-Z0-9\s]"]):
        raise HTTPException(422, "Use 8–128 characters, mixed case, a number and symbol.")
    try:
        with request.app.state.database.session() as session, session.begin():
            initial = session.get(AuthChallenge, payload.challenge_id)
            if not initial or initial.purpose != ChallengePurpose.RESET_PASSWORD:
                raise HTTPException(400, "Reset link is invalid or expired.")
            user = session.scalar(select(User).where(User.id == initial.user_id).with_for_update())
            challenge = session.scalar(select(AuthChallenge).where(AuthChallenge.id == payload.challenge_id)
                .with_for_update().execution_options(populate_existing=True))
            now = datetime.now(timezone.utc)
            allowed = bool(user and user.status == UserStatus.ACTIVE and user.email_verified_at
                and not challenge.consumed_at and challenge.expires_at > now
                and challenge.attempts < challenge.max_attempts
                and hmac.compare_digest(challenge.secret_hash, digest(token)))
            if allowed:
                user.password_hash = HASHER.hash(password)
                user.password_changed_at = now
                session.execute(update(AuthChallenge).where(AuthChallenge.user_id == user.id,
                    AuthChallenge.purpose == ChallengePurpose.RESET_PASSWORD,
                    AuthChallenge.consumed_at.is_(None)).values(consumed_at=now))
                session.execute(update(AuthSession).where(AuthSession.user_id == user.id,
                    AuthSession.revoked_at.is_(None)).values(revoked_at=now))
            elif not challenge.consumed_at and challenge.attempts < challenge.max_attempts:
                challenge.attempts += 1
            session.add(AuthAuditLog(user_id=user.id if user else None, event="reset_password",
                outcome=AuditOutcome.SUCCESS if allowed else AuditOutcome.FAILURE,
                ip_address=ip_address(request), context={}))
        if not allowed:
            raise HTTPException(400, "Reset link is invalid or expired.")
        response.delete_cookie(COOKIE, path="/", httponly=True,
            secure=request.app.state.settings.auth_cookie_secure, samesite="lax")
        return {"reset": True}
    except (SQLAlchemyError, DatabaseConfigurationError):
        raise HTTPException(503, "Unable to reset password. Please retry.") from None
