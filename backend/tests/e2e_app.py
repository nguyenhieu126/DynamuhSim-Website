"""Explicit local browser-test app with loopback DB, explicit Settings and stub SMTP."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import HASHER
from app.core.config import Settings
from app.db.database import create_database_engine, database_url
from app.db.models import Role, User, UserStatus
from app.main import create_app
import app.api.registration as registration
import app.api.password_reset as recovery

raw = os.environ.get("PBL6_TEST_DATABASE_URL", "")
url = database_url(SecretStr(raw))
if url.host not in {"localhost", "127.0.0.1", "::1"} or not url.database.startswith("pbl6_test_"):
    raise RuntimeError("E2E app requires an isolated loopback pbl6_test_* database")
engine = create_database_engine(SecretStr(raw))
with engine.begin() as connection:
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    config.attributes["connection"] = connection
    command.upgrade(config, "head")
with Session(engine) as session, session.begin():
    for role in Role:
        email = f"{role.value.lower()}@example.com"
        if session.scalar(select(User).where(User.email == email)) is None:
            session.add(User(email=email, full_name=f"Real Test {role.value.title()}", role=role,
                password_hash=HASHER.hash("Test-Only-Admin-2026!"), status=UserStatus.ACTIVE,
                email_verified_at=datetime.now(timezone.utc)))
engine.dispose()
mail = Path(os.environ.get("PBL6_E2E_MAIL_FILE", "/tmp/pbl6-rbac-mail.json"))
mail.write_text("[]"); mail.chmod(0o600)
def capture(email, code, link=None):
    messages = json.loads(mail.read_text())
    messages.append({"email": email, "code": code, "link": link})
    mail.write_text(json.dumps(messages))
registration.send_verification_invitation = lambda settings, email, code, link: capture(email, code, link)
registration.send_verification_email = lambda settings, email, code: capture(email, code)
recovery.send_password_reset_email = lambda *args: None
app = create_app(Settings(_env_file=None, database_url=SecretStr(raw), database_url_direct=None,
    settings_file=Path('/tmp/pbl6-rbac-settings.json'), cors_origins=['http://127.0.0.1:5174','http://localhost:8080'],
    public_web_url='http://127.0.0.1:5174', email_provider='smtp', smtp_host='stub.invalid',
    smtp_username='test-only', smtp_password=SecretStr('test-only'), email_from='test@example.invalid',
    otp_pepper=SecretStr('test-only-pepper-at-least-32-characters-long')))
