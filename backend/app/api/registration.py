"""Pending VIEWER registration and single-use, HMAC-protected email verification."""
import hashlib
import hmac
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4
from urllib.parse import urlencode

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from pydantic import BaseModel, ConfigDict, SecretStr
from sqlalchemy import func, insert, literal, select, true, update
from sqlalchemy.orm import aliased
from sqlalchemy.exc import SQLAlchemyError

from app.api.auth import HASHER, check_origin
from argon2.exceptions import InvalidHashError, VerificationError
from app.db.database import DatabaseConfigurationError
from app.db.transactions import transaction_locks
from app.db.models import AuthAuditLog, AuthChallenge, AuditOutcome, ChallengePurpose, Role, User, UserStatus
from app.services.verification_mail import MailUnavailable, require_mail_configuration, send_verification_email, send_verification_invitation

router = APIRouter(prefix="/api/auth", tags=["authentication"])
logger = logging.getLogger(__name__)


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    full_name: str
    email: str
    password: SecretStr


class ChallengeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    challenge_id: UUID


class VerifyRequest(ChallengeRequest):
    code: SecretStr


class ChallengeResponse(BaseModel):
    challenge_id: UUID
    email: str
    resend_after: int = 60
    delivery_status: str = "queued"


def ip_address(request):
    return request.client.host[:45] if request.client else "unknown"


def otp_hash(settings, challenge_id, code):
    return hmac.new(settings.otp_pepper.get_secret_value().encode(),
                    f"VERIFY_EMAIL:{challenge_id}:{code}".encode(), hashlib.sha256).hexdigest()


def lock(session, key):
    transaction_locks(session, key)


def audit(session, request, event, user=None, success=True):
    session.add(AuthAuditLog(user_id=user.id if user else None, event=event,
                            outcome=AuditOutcome.SUCCESS if success else AuditOutcome.FAILURE,
                            ip_address=ip_address(request), context={}))


def delivery_limit(session, request, user, now, *, email=None):
    if email is not None:
        account = select(User).where(User.email == email).with_for_update().cte("registration_account")
        user = aliased(User, account)
    # All processes share these counters. Never trust forwarded IP headers here.
    latest = (select(func.max(AuthChallenge.created_at)).where(
        AuthChallenge.user_id == user.id, AuthChallenge.purpose == ChallengePurpose.VERIFY_EMAIL
    ).correlate_except(AuthChallenge).scalar_subquery()) if user else literal(None)
    counts = select(
        func.count().filter(AuthAuditLog.ip_address == ip_address(request)).label("count_ip"),
        (func.count().filter(AuthAuditLog.user_id == user.id) if user else literal(0)).label("count_user"),
        latest.label("last_sent"),
    ).where(AuthAuditLog.event.in_(["register", "resend_verification"]),
            AuthAuditLog.created_at > now - timedelta(hours=1))
    if email is None:
        count_ip, count_user, last_sent = session.execute(counts).one()
    else:
        limits = counts.correlate(user).lateral("delivery_limits")
        anchor = select(literal(1).label("anchor")).subquery()
        user, count_ip, count_user, last_sent = session.execute(select(
            user, limits.c.count_ip, limits.c.count_user, limits.c.last_sent,
        ).select_from(anchor).outerjoin(user, true()).join(limits, true())).one()
    if count_ip >= 10 or count_user >= 5:
        raise HTTPException(429, "Please try again later.", headers={"Retry-After": "3600"})
    if last_sent and (now - last_sent).total_seconds() < 60:
        raise HTTPException(429, "Wait before requesting another code.", headers={"Retry-After": "60"})
    return user


def deliver_verification(app, user_id, destination, challenge_id, code, verification_link=None):
    # Account/challenge are committed before scheduling mail; SMTP never holds auth locks.
    try:
        if verification_link:
            send_verification_invitation(app.state.settings, destination, code, verification_link)
        else:
            send_verification_email(app.state.settings, destination, code)
        outcome = AuditOutcome.SUCCESS
    except MailUnavailable:
        logger.warning("Verification email unavailable; check Brevo SMTP and verified sender.")
        outcome = AuditOutcome.FAILURE
    try:
        with app.state.database.session() as session, session.begin():
            statement = insert(AuthAuditLog).values(id=uuid4(), user_id=user_id,
                event="verification_delivery", outcome=outcome, context={})
            if outcome == AuditOutcome.FAILURE:
                statement = statement.add_cte(update(AuthChallenge).where(
                    AuthChallenge.id == challenge_id, AuthChallenge.consumed_at.is_(None)
                ).values(consumed_at=datetime.now(timezone.utc)).cte("invalidate_failed_delivery"))
            session.execute(statement)
    except (SQLAlchemyError, DatabaseConfigurationError):
        logger.warning("Verification delivery audit unavailable.")


def issue(session, request, user, now, background, event="register", new_user=None, verification_origin=None):
    code = f"{secrets.randbelow(1000000):06d}"
    challenge_id = uuid4()
    previous = update(AuthChallenge).where(AuthChallenge.user_id == user.id,
        AuthChallenge.purpose == ChallengePurpose.VERIFY_EMAIL, AuthChallenge.consumed_at.is_(None)
    ).values(consumed_at=now).cte("consume_previous")
    log = insert(AuthAuditLog).values(id=uuid4(), user_id=user.id, event=event,
        outcome=AuditOutcome.SUCCESS, ip_address=ip_address(request), context={}).cte("delivery_request")
    statement = insert(AuthChallenge).values(id=challenge_id, user_id=user.id,
        destination_email=user.email, purpose=ChallengePurpose.VERIFY_EMAIL, attempts=0, max_attempts=5,
        created_at=now, expires_at=now + timedelta(minutes=5),
        secret_hash=otp_hash(request.app.state.settings, challenge_id, code)
    ).add_cte(previous, log)
    if new_user is not None:
        statement = statement.add_cte(new_user)
    session.execute(statement)
    if verification_origin:
        link = verification_origin + "/verify-email#" + urlencode({"challenge_id": str(challenge_id), "email": user.email})
        background.add_task(deliver_verification, request.app, user.id, user.email, challenge_id, code, link)
    else:
        background.add_task(deliver_verification, request.app, user.id, user.email, challenge_id, code)
    return ChallengeResponse(challenge_id=challenge_id, email=user.email)


def unavailable(request, error):
    if isinstance(error, MailUnavailable):
        logger.warning("Verification email unavailable; check SMTP credentials and verified sender in Brevo.")
        # Record failed sends as well so SMTP outages cannot bypass delivery limits.
        try:
            with request.app.state.database.session() as session, session.begin():
                audit(session, request, "register", success=False)
        except (SQLAlchemyError, DatabaseConfigurationError):
            pass
    raise HTTPException(503, "Unable to send verification code. Please retry.") from None


def registration_details(payload):
    email = payload.email.strip().lower()
    name = payload.full_name.strip()
    password = payload.password.get_secret_value()
    if (not 1 <= len(name) <= 255 or len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email)
            or not 8 <= len(password) <= 128 or not all(re.search(rule, password) for rule in [r"[a-z]", r"[A-Z]", r"[0-9]", r"[^a-zA-Z0-9\s]"])):
        raise HTTPException(422, "Check your registration details.")
    return email, name, password


@router.post("/register", response_model=ChallengeResponse, status_code=201)
def register(payload: RegisterRequest, request: Request, background: BackgroundTasks):
    check_origin(request)
    email, name, password = registration_details(payload)
    try:
        require_mail_configuration(request.app.state.settings)
        with request.app.state.database.session() as session, session.begin():
            transaction_locks(session, "registration-ip:" + ip_address(request), "registration-email:" + email)
            now = datetime.now(timezone.utc)
            user = delivery_limit(session, request, None, now, email=email)
            if user:
                try:
                    valid = HASHER.verify(user.password_hash, password)
                except (VerificationError, InvalidHashError):
                    valid = False
                if not valid or user.status != UserStatus.PENDING:
                    # Same public failure for active, disabled and mismatched pending accounts.
                    audit(session, request, "register", success=False)
                    result = None
                else:
                    result = issue(session, request, user, now, background)
            else:
                user = User(id=uuid4(), email=email, full_name=name, password_hash=HASHER.hash(password),
                            role=Role.VIEWER, status=UserStatus.PENDING)
                new_user = insert(User).values(id=user.id, email=email, full_name=name,
                    password_hash=user.password_hash, role=Role.VIEWER, status=UserStatus.PENDING).cte("new_user")
                result = issue(session, request, user, now, background, new_user=new_user)
        if result is None:
            raise HTTPException(409, "Unable to create account. Sign in or try another email.")
        return result
    except (MailUnavailable, SQLAlchemyError, DatabaseConfigurationError) as error:
        unavailable(request, error)


def challenge_user(session, request, challenge_id):
    initial = session.get(AuthChallenge, challenge_id)
    if initial is None or initial.purpose != ChallengePurpose.VERIFY_EMAIL:
        raise HTTPException(400, "Code is invalid or expired.")
    lock(session, "registration-email:" + initial.destination_email)
    user = session.scalar(select(User).where(User.id == initial.user_id).with_for_update())
    challenge = session.scalar(select(AuthChallenge).where(AuthChallenge.id == challenge_id).with_for_update().execution_options(populate_existing=True))
    if not user or user.status != UserStatus.PENDING or challenge.consumed_at:
        raise HTTPException(400, "Code is invalid or expired.")
    return challenge, user


@router.post("/verify-email")
def verify_email(payload: VerifyRequest, request: Request):
    check_origin(request)
    code = payload.code.get_secret_value()
    if not re.fullmatch(r"[0-9]{6}", code):
        raise HTTPException(400, "Enter six digits.")
    try:
        settings = request.app.state.settings
        if not settings.otp_pepper or len(settings.otp_pepper.get_secret_value()) < 32:
            raise MailUnavailable()
        with request.app.state.database.session() as session, session.begin():
            challenge, user = challenge_user(session, request, payload.challenge_id)
            now = datetime.now(timezone.utc)
            allowed = (challenge.expires_at > now and challenge.attempts < challenge.max_attempts
                       and hmac.compare_digest(challenge.secret_hash, otp_hash(settings, challenge.id, code)))
            if allowed:
                user.email_verified_at = now
                user.status = UserStatus.ACTIVE
                session.execute(update(AuthChallenge).where(AuthChallenge.user_id == user.id,
                    AuthChallenge.purpose == ChallengePurpose.VERIFY_EMAIL,
                    AuthChallenge.consumed_at.is_(None)).values(consumed_at=now))
            elif challenge.attempts < challenge.max_attempts:
                challenge.attempts += 1
            audit(session, request, "verify_email", user, allowed)
        if not allowed:
            raise HTTPException(400, "Code is invalid or expired.")
        return {"verified": True}
    except (MailUnavailable, SQLAlchemyError, DatabaseConfigurationError):
        raise HTTPException(503, "Unable to verify email. Please retry.") from None


@router.post("/resend-verification", response_model=ChallengeResponse)
def resend(payload: ChallengeRequest, request: Request, background: BackgroundTasks):
    check_origin(request)
    try:
        require_mail_configuration(request.app.state.settings)
        with request.app.state.database.session() as session, session.begin():
            lock(session, "registration-ip:" + ip_address(request))
            challenge, user = challenge_user(session, request, payload.challenge_id)
            now = datetime.now(timezone.utc)
            delivery_limit(session, request, user, now)
            result = issue(session, request, user, now, background, "resend_verification")
            return result
    except (MailUnavailable, SQLAlchemyError, DatabaseConfigurationError) as error:
        unavailable(request, error)
