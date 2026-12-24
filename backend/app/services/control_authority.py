"""Short, account-bound motion grants; database refresh stays off the command path."""
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import RLock

from sqlalchemy import select
from app.db.models import AuthSession, User, UserStatus, Role


@dataclass
class Grant:
    user_id: object
    auth_id: object
    token_hash: str
    expires: float
    fresh_until: float


class ControlAuthority:
    # How long the last confirmed grant survives without the database. A sign-out, role change or
    # disabled account made through this backend revokes at once and never waits for this.
    TTL = 120.

    def __init__(self):
        self.lock = RLock()
        self.grants = {}

    def remember(self, key, user_id, auth_id, token_hash, expires):
        with self.lock:
            self.grants[key] = Grant(user_id, auth_id, token_hash, expires,
                                     min(time.monotonic()+self.TTL, time.monotonic()+expires-time.time()))

    def valid(self, key, token_hash):
        with self.lock:
            grant = self.grants.get(key)
            return bool(grant and grant.token_hash == token_hash
                        and time.monotonic() < grant.fresh_until and time.time() < grant.expires)

    def remove(self, *, auth_id=None, user_id=None, keys=()):
        with self.lock:
            removed = {key for key, grant in self.grants.items()
                       if key in keys or (auth_id is not None and grant.auth_id == auth_id)
                       or (user_id is not None and grant.user_id == user_id)}
            for key in removed:
                self.grants.pop(key, None)
            return removed

    def prune(self, active):
        with self.lock:
            return self.remove(keys=set(self.grants)-set(active))

    def refresh(self, database, keys):
        with self.lock:
            pending = {k: g for k, g in self.grants.items() if k in keys}
        if not pending:
            return set()
        began = time.monotonic()
        try:
            with database.session() as session:
                rows = session.execute(select(AuthSession.id, AuthSession.user_id,
                    AuthSession.token_hash, AuthSession.expires_at).join(User, User.id == AuthSession.user_id).where(
                    AuthSession.id.in_({g.auth_id for g in pending.values()}),
                    AuthSession.revoked_at.is_(None), AuthSession.expires_at > datetime.now(timezone.utc),
                    User.status == UserStatus.ACTIVE, User.email_verified_at.is_not(None),
                    User.role.in_([Role.ADMIN, Role.OPERATOR]))).all()
            valid = {row.id: row for row in rows}
        except Exception:
            # No answer is not a revocation: one dropped database connection used to STOP the robot.
            # The confirmed grant keeps its own deadline (TTL), so an outage still ends it.
            with self.lock:
                expired = {k for k, g in pending.items()
                           if self.grants.get(k) is g and time.monotonic() >= g.fresh_until}
                for key in expired:
                    self.grants.pop(key, None)
            return expired
        revoked = set()
        with self.lock:
            for key, grant in pending.items():
                if self.grants.get(key) is not grant:
                    continue  # Logout/revocation while query was in flight cannot be undone.
                row = valid.get(grant.auth_id)
                if (row is None or row.user_id != grant.user_id or row.token_hash != grant.token_hash
                        or began+self.TTL <= time.monotonic()):
                    self.grants.pop(key, None)
                    revoked.add(key)
                else:
                    grant.expires = row.expires_at.timestamp()
                    grant.fresh_until = min(began+self.TTL, time.monotonic()+grant.expires-time.time())
        return revoked
