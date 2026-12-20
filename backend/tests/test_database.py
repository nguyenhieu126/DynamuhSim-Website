"""Unit tests are offline. Integration tests only accept a dedicated loopback DB."""
import io
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.bootstrap import BootstrapError, bootstrap_admin
from app.db.cli import main
from app.db.database import (Database, DatabaseConfigurationError, connection_status,
                             create_database_engine, database_url)
from app.db.models import (AuthAuditLog, AuthChallenge, AuthSession, AuditOutcome,
                           Base, ChallengePurpose, Role, User, UserStatus)
from app.main import create_app

BACKEND = Path(__file__).resolve().parents[1]


def migration_config(connection=None):
    config = Config(str(BACKEND / "alembic.ini"))
    if connection is not None:
        config.attributes["connection"] = connection
    return config


def test_secrets_are_optional_and_excluded_from_settings(monkeypatch):
    monkeypatch.setenv("PBL6_DATABASE_URL", "postgresql://user:secret-password@example.invalid/db")
    config = Settings(_env_file=None)
    assert isinstance(config.database_url, SecretStr)
    for value in (repr(config), str(config.model_dump()), config.model_dump_json()):
        assert "secret-password" not in value
        assert "database_url" not in value
    monkeypatch.setenv("PBL6_DATABASE_URL", "")
    monkeypatch.setenv("PBL6_DATABASE_URL_DIRECT", "")
    config = Settings(_env_file=None)
    assert config.database_url is None and config.database_url_direct is None


def test_url_driver_tls_and_direct_pooler_guards():
    url = database_url(SecretStr("postgres://user:password@ep-example.neon.tech/db?channel_binding=require"))
    assert url.drivername == "postgresql+psycopg"
    assert url.query["sslmode"] == "require"
    assert url.query["channel_binding"] == "require"
    for raw in ["not-a-url-secret", "sqlite:///tmp/test.db", "postgresql://user:secret@remote.invalid/db?sslmode=disable"]:
        with pytest.raises(DatabaseConfigurationError) as error:
            database_url(SecretStr(raw))
        assert raw not in str(error.value)
    with pytest.raises(DatabaseConfigurationError):
        create_database_engine(SecretStr("postgresql://u:p@ep-example-pooler.neon.tech/db"), direct=True)


def test_database_is_lazy_and_health_does_not_change_demo_contract(tmp_path):
    config = Settings(_env_file=None, database_url=None, database_url_direct=None, settings_file=tmp_path / "settings.json")
    database = Database(config)
    assert database._engine is None and database.health() == "not_configured"
    with TestClient(create_app(config)) as client:
        assert client.get("/api/health/database").json() == {"status": "not_configured"}
        assert client.get("/api/health/database").status_code == 503
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/robot/telemetry").status_code == 401


def test_failed_database_health_is_redacted(tmp_path):
    config = Settings(_env_file=None, database_url=SecretStr("postgresql://user:do-not-leak@127.0.0.1/test"), settings_file=tmp_path / "settings.json")
    app = create_app(config)
    with patch("app.db.database.connection_status", side_effect=OperationalError("secret sql", {}, Exception("do-not-leak"))):
        with TestClient(app) as client:
            response = client.get("/api/health/database")
    assert response.status_code == 503 and response.json() == {"status": "unavailable"}
    assert "do-not-leak" not in response.text


def test_cli_refuses_noninteractive_admin_without_connecting(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    with patch("app.db.cli.create_database_engine") as factory:
        assert main(["bootstrap-admin", "--email", "admin@example.com", "--name", "Admin"]) == 1
        factory.assert_not_called()
    assert "interactive terminal" in capsys.readouterr().err


def test_offline_migration_never_connects():
    output = io.StringIO()
    config = migration_config()
    config.output_buffer = output
    with patch("app.db.database.create_database_engine", side_effect=AssertionError("offline must not connect")):
        command.upgrade(config, "head", sql=True)
    sql = output.getvalue()
    for table in ["users", "auth_sessions", "auth_challenges", "auth_audit_logs", "notifications", "room_captures"]:
        assert f"CREATE TABLE {table}" in sql
    assert "DEFAULT 'VIEWER'" in sql


@pytest.fixture
def pg_engine():
    raw = os.environ.get("PBL6_TEST_DATABASE_URL")
    if not raw:
        pytest.skip("Set PBL6_TEST_DATABASE_URL to a dedicated local pbl6_test_* PostgreSQL database")
    url = database_url(SecretStr(raw))
    # Never allow integration fixture DDL against Neon or a non-test database.
    if url.host not in {"localhost", "127.0.0.1", "::1"} or not url.database.startswith("pbl6_test_"):
        pytest.fail("Refusing database tests: loopback host and pbl6_test_* database required")
    schema = "pbl6_test_" + uuid.uuid4().hex
    admin = create_database_engine(SecretStr(raw), direct=True)
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(url.update_query_dict({"options": f"-csearch_path={schema}"}),
                           hide_parameters=True, connect_args={"prepare_threshold": None, "connect_timeout": 5})
    try:
        with engine.begin() as connection:
            command.upgrade(migration_config(connection), "head")
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def user(**overrides):
    return User(email="viewer@example.com", full_name="Viewer", password_hash="test-only-hash", **overrides)


def test_postgresql_connectivity_migration_roundtrip_and_metadata(pg_engine):
    assert connection_status(pg_engine) == "ok"
    assert set(inspect(pg_engine).get_table_names()) == {"alembic_version", "users", "auth_sessions", "auth_challenges", "auth_audit_logs", "notifications", "room_captures"}
    with pg_engine.connect() as connection:
        assert compare_metadata(MigrationContext.configure(connection, opts={"compare_type": True, "compare_server_default": True}), Base.metadata) == []
    with pg_engine.begin() as connection:
        config = migration_config(connection)
        command.downgrade(config, "base")
        assert set(inspect(connection).get_table_names()) == {"alembic_version"}
        command.upgrade(config, "head")


def test_postgresql_default_viewer_and_canonical_email_uniqueness(pg_engine):
    with Session(pg_engine) as session:
        item = User(email=" Viewer@Example.com ", full_name="Viewer", password_hash="test-only-hash")
        session.add(item); session.commit()
        assert item.email == "viewer@example.com" and item.role == Role.VIEWER
        assert item.status == UserStatus.PENDING and item.email_verified_at is None
        session.add(user())
        with pytest.raises(IntegrityError):
            session.commit()
    with pg_engine.begin() as connection:
        # Server defaults protect non-ORM registration callers too.
        connection.execute(text("INSERT INTO users (id, email, full_name, password_hash) VALUES (:id, :email, 'Raw', 'test-hash')"), {"id": uuid.uuid4(), "email": "raw@example.com"})
        assert connection.scalar(text("SELECT role FROM users WHERE email = 'raw@example.com'")) == "VIEWER"
    for change in ["UPDATE users SET role='ROOT'", "UPDATE users SET email='UPPER@EXAMPLE.COM'", "UPDATE users SET status='ACTIVE'"]:
        with pytest.raises(IntegrityError):
            with pg_engine.begin() as connection:
                connection.execute(text(change))


def test_postgresql_hash_storage_expiry_attempts_and_foreign_keys(pg_engine):
    now = datetime.now(timezone.utc)
    with Session(pg_engine) as session:
        item = user(); session.add(item); session.flush()
        session.add_all([
            AuthSession(user_id=item.id, token_hash="a" * 64, expires_at=now + timedelta(hours=1)),
            AuthChallenge(user_id=item.id, destination_email=item.email, purpose=ChallengePurpose.VERIFY_EMAIL, secret_hash="b" * 64, expires_at=now + timedelta(minutes=5)),
            AuthAuditLog(user_id=item.id, target_user_id=item.id, event="sample_test", outcome=AuditOutcome.SUCCESS),
        ])
        session.commit()
        saved_session = session.scalar(select(AuthSession))
        challenge = session.scalar(select(AuthChallenge))
        assert saved_session.expires_at.tzinfo is not None and saved_session.revoked_at is None
        assert challenge.attempts == 0 and challenge.max_attempts == 5 and challenge.consumed_at is None
        challenge.attempts = 6
        with pytest.raises(IntegrityError): session.commit()
        session.rollback()
        saved_session.expires_at = now - timedelta(days=1)
        with pytest.raises(IntegrityError): session.commit()
        session.rollback()
        session.delete(item); session.commit()
        assert session.scalar(select(AuthSession)) is None and session.scalar(select(AuthChallenge)) is None
        audit = session.scalar(select(AuthAuditLog))
        assert audit.user_id is None and audit.target_user_id is None


def test_bootstrap_is_hashed_atomic_audited_and_first_admin_only(pg_engine):
    password = "Test-Admin-Passphrase-2026!"
    bootstrap_admin(pg_engine, " ADMIN@EXAMPLE.COM ", "First Admin", password)
    with Session(pg_engine) as session:
        admin = session.scalar(select(User))
        assert admin.role == Role.ADMIN and admin.status == UserStatus.ACTIVE
        assert admin.email_verified_at and admin.password_hash.startswith("$argon2id$")
        assert PasswordHasher().verify(admin.password_hash, password)
        assert password not in admin.password_hash
        assert session.scalar(select(AuthAuditLog)).event == "bootstrap_admin"
    with pytest.raises(BootstrapError, match="already exists"):
        bootstrap_admin(pg_engine, "second@example.com", "Second Admin", password)
    with Session(pg_engine) as session:
        assert len(session.scalars(select(User)).all()) == 1
        assert len(session.scalars(select(AuthAuditLog)).all()) == 1


def test_bootstrap_never_promotes_existing_email_and_rejects_weak_password(pg_engine):
    with Session(pg_engine) as session:
        session.add(user()); session.commit()
    with pytest.raises(BootstrapError, match="never promotes"):
        bootstrap_admin(pg_engine, "viewer@example.com", "Existing Viewer", "Test-Admin-Passphrase-2026!")
    with pytest.raises(BootstrapError, match="12"):
        bootstrap_admin(pg_engine, "new@example.com", "Admin", "short")
    with Session(pg_engine) as session:
        assert session.scalar(select(User)).role == Role.VIEWER
        assert session.scalar(select(AuthAuditLog)) is None


def test_concurrent_bootstrap_creates_only_one_admin(pg_engine):
    from concurrent.futures import ThreadPoolExecutor

    def create(index):
        try:
            bootstrap_admin(pg_engine, f"admin{index}@example.com", "Admin", "Test-Admin-Passphrase-2026!")
            return "created"
        except BootstrapError:
            return "refused"

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sorted(executor.map(create, [1, 2])) == ["created", "refused"]
    with Session(pg_engine) as session:
        assert len(session.scalars(select(User)).all()) == 1
        assert len(session.scalars(select(AuthAuditLog)).all()) == 1


def test_migrated_database_health_and_uncommitted_session_rollback(pg_engine, tmp_path):
    config = Settings(_env_file=None, database_url=SecretStr("postgresql://unused:unused@127.0.0.1/pbl6_test_unused"),
                      database_url_direct=None, settings_file=tmp_path / "settings.json")
    app = create_app(config)
    app.state.database._engine = pg_engine
    with TestClient(app) as client:
        assert client.get("/api/health/database").json() == {"status": "ok"}
        assert client.get("/api/health/database").status_code == 200
        with app.state.database.session() as session:
            session.add(user()); session.flush()
        with Session(pg_engine) as session:
            assert session.scalar(select(User)) is None


def test_startup_prepares_read_only_connections_before_accepting_requests(pg_engine, tmp_path):
    from sqlalchemy import event
    statements = []
    def record(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)
    config = Settings(_env_file=None,
        database_url=SecretStr("postgresql://unused:unused@127.0.0.1/pbl6_test_unused"),
        settings_file=tmp_path / "settings.json")
    app = create_app(config)
    app.state.database._engine = pg_engine
    event.listen(pg_engine, "before_cursor_execute", record)
    try:
        with TestClient(app) as client:
            # Startup only performs harmless probes, before serving any auth request.
            assert statements == ["SELECT 1", "SELECT 1"]
            assert client.get("/api/health").status_code == 200
            response = client.get("/api/auth/me")
            assert response.status_code == 401
            assert response.headers["server-timing"].startswith("app;dur=")
    finally:
        event.remove(pg_engine, "before_cursor_execute", record)


def test_warmup_failure_does_not_block_status_or_expose_credentials(tmp_path, caplog):
    config = Settings(_env_file=None, database_url=None, settings_file=tmp_path / "settings.json")
    with patch.object(Database, "warmup", side_effect=DatabaseConfigurationError("private-connection-secret")):
        with TestClient(create_app(config)) as client:
            assert client.get("/api/health").status_code == 200
            assert client.get("/api/auth/me").status_code == 401
    assert "private-connection-secret" not in caplog.text


def test_notification_migration_preserves_existing_accounts(pg_engine):
    existing_email = "existing@example.com"
    with pg_engine.begin() as connection:
        config = migration_config(connection)
        # Only the dedicated test schema is downgraded.
        command.downgrade(config, "20261127_0001")
        existing_id = uuid.uuid4()
        connection.execute(text(
            "INSERT INTO users (id, email, full_name, password_hash) "
            "VALUES (:id, :email, 'Existing account', 'test-hash')"
        ), {"id": existing_id, "email": existing_email})
        command.upgrade(config, "head")
        assert connection.scalar(text("SELECT id FROM users WHERE email = :email"),
                                 {"email": existing_email}) == existing_id
        assert connection.scalar(text("SELECT count(*) FROM notifications")) == 0
        assert compare_metadata(MigrationContext.configure(
            connection, opts={"compare_type": True, "compare_server_default": True}),
            Base.metadata) == []


def test_room_capture_migration_roundtrip_keeps_existing_notifications(pg_engine):
    with pg_engine.begin() as connection:
        config = migration_config(connection)
        command.downgrade(config, "20261219_0002")
        assert "room_captures" not in inspect(connection).get_table_names()
        user_id = uuid.uuid4()
        connection.execute(text(
            "INSERT INTO users (id, email, full_name, password_hash) "
            "VALUES (:id, 'keep@example.com', 'Keep', 'test-hash')"), {"id": user_id})
        connection.execute(text(
            "INSERT INTO notifications (id, user_id, event_id, type, severity, title, message, recipient_email) "
            "VALUES (:id, :user, 'GOAL_REACHED:x', 'GOAL_REACHED', 'SUCCESS', 't', 'm', 'keep@example.com')"),
            {"id": uuid.uuid4(), "user": user_id})
        with pytest.raises(Exception):
            with connection.begin_nested():
                connection.execute(text(
                    "INSERT INTO notifications (id, user_id, event_id, type, severity, title, message, recipient_email) "
                    "VALUES (:id, :user, 'ROOM_CAPTURE:x', 'ROOM_RECOGNIZED', 'SUCCESS', 't', 'm', 'keep@example.com')"),
                    {"id": uuid.uuid4(), "user": user_id})
        command.upgrade(config, "head")
        connection.execute(text(
            "INSERT INTO notifications (id, user_id, event_id, type, severity, title, message, recipient_email) "
            "VALUES (:id, :user, 'ROOM_CAPTURE:y', 'ROOM_UNVERIFIED', 'WARNING', 't', 'm', 'keep@example.com')"),
            {"id": uuid.uuid4(), "user": user_id})
        connection.execute(text(
            "INSERT INTO room_captures (id, \"trigger\", robot_name, captured_at, image_path, image_width, image_height, image_bytes) "
            "VALUES (:id, 'manual', 'PBL6-01', now(), 'x.jpg', 640, 480, 100)"), {"id": "manual-" + "a" * 32})
        with pytest.raises(Exception):
            with connection.begin_nested():
                connection.execute(text(
                    "INSERT INTO room_captures (id, \"trigger\", goal_id, robot_name, captured_at, image_path, image_width, image_height, image_bytes) "
                    "VALUES (:id, 'manual', :id, 'PBL6-01', now(), 'x.jpg', 640, 480, 100)"), {"id": "b" * 32})
        assert compare_metadata(MigrationContext.configure(
            connection, opts={"compare_type": True, "compare_server_default": True}), Base.metadata) == []
        # Downgrade removes only ROOM_* notifications and the capture table.
        command.downgrade(config, "20261219_0002")
        assert connection.scalar(text("SELECT count(*) FROM notifications")) == 1
        assert "room_captures" not in inspect(connection).get_table_names()
        command.upgrade(config, "head")
