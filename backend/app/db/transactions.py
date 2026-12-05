"""Batch independent PostgreSQL lock commands into one network exchange."""
import hashlib

import psycopg

from app.db.database import DatabaseConfigurationError


def transaction_locks(session, *keys: str):
    # Keep the SQLAlchemy transaction as owner; pipeline only these result-free commands.
    # The server executes them in order, before subsequent reads obtain their snapshot.
    connection = session.connection().connection.driver_connection
    try:
        with connection.pipeline():
            connection.execute("SET LOCAL lock_timeout = '5s'")
            for key in keys:
                number = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], signed=True)
                connection.execute("SELECT pg_advisory_xact_lock(%s)", (number,))
    except psycopg.Error:
        raise DatabaseConfigurationError("Database transaction locking is unavailable.") from None
