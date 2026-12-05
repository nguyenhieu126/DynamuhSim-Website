"""Alembic uses ONLY the direct database URL, never the runtime pooler URL."""
from alembic import context

from app.core.config import Settings
from app.db.database import create_database_engine
from app.db.models import Base

config = context.config


def migrate(connection):
    context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True,
                      compare_server_default=True)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    # Reviewable PostgreSQL SQL without reading credentials or contacting any server.
    context.configure(dialect_name="postgresql", target_metadata=Base.metadata,
                      literal_binds=True, dialect_opts={"paramstyle": "named"},
                      compare_type=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    # Tests pass an already-validated isolated connection. Normal CLI reads SecretStr.
    connection = config.attributes.get("connection")
    if connection is not None:
        migrate(connection)
    else:
        settings = Settings()
        engine = create_database_engine(settings.database_url_direct, direct=True)
        try:
            with engine.connect() as connection:
                migrate(connection)
        finally:
            engine.dispose()
