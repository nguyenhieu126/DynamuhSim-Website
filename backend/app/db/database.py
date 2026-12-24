"""Lazy SQLAlchemy/Psycopg connections. No startup DDL or automatic migrations."""
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from pydantic import SecretStr
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine, URL, make_url
from sqlalchemy.exc import DisconnectionError, SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.core.config import Settings


# A pooled connection used this recently is trusted without a liveness query. The hosted database is
# ~270 ms away, so an unconditional pre-ping added a full round trip to every single request.
PING_AFTER_IDLE_S = 20.


class DatabaseConfigurationError(ValueError):
    pass


def database_url(secret: SecretStr | None) -> URL:
    if secret is None:
        raise DatabaseConfigurationError("Database URL is not configured.")
    try:
        url = make_url(secret.get_secret_value())
        if url.drivername not in {"postgres", "postgresql", "postgresql+psycopg"} or not url.host or not url.database:
            raise ValueError
        url = url.set(drivername="postgresql+psycopg")
        if url.host not in {"localhost", "127.0.0.1", "::1"}:
            if url.query.get("sslmode", "require") not in {"require", "verify-ca", "verify-full"}:
                raise ValueError
            url = url.update_query_dict({"sslmode": url.query.get("sslmode", "require")})
        return url
    except (ValueError, TypeError, SQLAlchemyError):
        # Never include input URLs or chain an exception containing credentials.
        raise DatabaseConfigurationError("Expected a PostgreSQL URL with TLS for remote hosts.") from None


def create_database_engine(secret: SecretStr | None, *, direct: bool = False) -> Engine:
    url = database_url(secret)
    if direct and "-pooler." in (url.host or ""):
        raise DatabaseConfigurationError("A direct PostgreSQL endpoint is required for migrations and Admin bootstrap.")
    options = {"poolclass": NullPool} if direct else {"pool_size": 5, "max_overflow": 0, "pool_timeout": 5, "pool_use_lifo": True}
    # Without these limits a Wi-Fi change leaves requests waiting on a dead TCP connection for minutes.
    network = {"keepalives": 1, "keepalives_idle": 10, "keepalives_interval": 5, "keepalives_count": 3,
               "tcp_user_timeout": 8000}
    engine = create_engine(url, echo=False, hide_parameters=True,
                           connect_args={"connect_timeout": 5, "prepare_threshold": None, **network}, **options)
    if not direct:
        ping_idle_connections(engine)
    return engine


def ping_idle_connections(engine: Engine):
    """Like pool_pre_ping, but only for connections that sat idle long enough to have been dropped."""
    @event.listens_for(engine, "checkin")
    def released(_connection, record):
        record.info["released_at"] = time.monotonic()

    @event.listens_for(engine, "checkout")
    def acquired(connection, record, _proxy):
        released_at = record.info.get("released_at")
        if released_at is None or time.monotonic() - released_at < PING_AFTER_IDLE_S:
            return
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
            connection.rollback()
        except Exception:
            # The pool discards this connection and retries with a fresh one.
            raise DisconnectionError() from None


def connection_status(engine: Engine) -> str:
    # Explicit read-only transaction; no table inspection, schema changes or writes.
    with engine.connect() as connection:
        connection.execute(text("SET TRANSACTION READ ONLY"))
        connection.execute(text("SET LOCAL statement_timeout = '5s'"))
        return "ok" if connection.scalar(text("SELECT 1")) == 1 else "unavailable"


class Database:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._engine: Engine | None = None

    @property
    def engine(self) -> Engine:
        if self._engine is None:
            self._engine = create_database_engine(self.settings.database_url)
        return self._engine

    @contextmanager
    def session(self):
        with Session(self.engine, expire_on_commit=False, autoflush=False) as session:
            # Callers explicitly commit; exceptional/unfinished work rolls back on close.
            yield session

    @contextmanager
    def read_session(self):
        """One-statement reads: autocommit skips the BEGIN and ROLLBACK round trips."""
        with Session(self.engine.execution_options(isolation_level="AUTOCOMMIT"),
                     expire_on_commit=False, autoflush=False) as session:
            yield session

    def health(self) -> str:
        if self.settings.database_url is None:
            return "not_configured"
        try:
            return connection_status(self.engine)
        except (SQLAlchemyError, DatabaseConfigurationError):
            return "unavailable"

    def warmup(self):
        # Establish TLS/dialect state before readiness, rather than on the first sign-in.
        # No timer/keep-alive, account queries, DDL or automatic migrations.
        if self.settings.database_url is None:
            return
        engine = self.engine
        def connect(_):
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        with ThreadPoolExecutor(max_workers=2) as workers:
            list(workers.map(connect, range(2)))

    def dispose(self):
        if self._engine is not None:
            self._engine.dispose()
