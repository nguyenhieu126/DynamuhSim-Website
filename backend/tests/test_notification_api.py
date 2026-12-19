from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient

from app.api.auth import COOKIE, digest
from app.core.config import Settings
from app.db.models import AuthSession, Base, Role, User, UserStatus
from app.main import create_app


def test_notifications_are_scoped_and_read_state_is_persistent():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Base.metadata.create_all(engine)
    from app.db.models import Notification
    now = datetime.now(timezone.utc)
    with Session(engine) as session:
        users = [User(email=f"{n}@example.com", full_name=n, password_hash="test",
                      role=Role.ADMIN, status=UserStatus.ACTIVE, email_verified_at=now)
                 for n in ("one", "two")]
        session.add_all(users)
        session.flush()
        ids = [u.id for u in users]
        records = [Notification(user_id=u.id, event_id="test-event", type="GOAL_REACHED",
                                severity="SUCCESS", title="Goal reached", message="Completed",
                                recipient_email=u.email, email_status="PENDING")
                   for u in users]
        token = "a" * 43
        session.add(AuthSession(user_id=ids[0], token_hash=digest(token),
                                expires_at=now + timedelta(hours=1)))
        session.add_all(records)
        session.flush()
        record_ids = [n.id for n in records]
        session.commit()
    app = create_app(Settings(_env_file=None, database_url=None))
    app.state.database._engine = engine
    with TestClient(app, headers={"Origin": "http://localhost:8080"}) as client:
        assert client.get("/api/notifications").status_code == 401
        client.cookies.set(COOKIE, token)
        result = client.get("/api/notifications").json()
        assert result["unread_count"] == result["total"] == 1
        assert result["user_id"] == str(ids[0])
        assert result["items"][0]["id"] == str(record_ids[0])
        assert "recipient_email" not in result["items"][0]
        with client.websocket_connect("/ws/telemetry?notifications=1") as socket:
            for _ in range(8):
                frame = socket.receive_json()
                if "notifications" in frame:
                    break
            assert frame["notifications"]["unread_count"] == 1
            assert [item["id"] for item in frame["notifications"]["items"]] == [str(record_ids[0])]
        assert client.get(f"/api/notifications/{record_ids[1]}").status_code == 404
        assert client.post(f"/api/notifications/{record_ids[1]}/read").status_code == 404
        assert client.post(f"/api/notifications/read-all?expected_user_id={ids[1]}").status_code == 409
        assert client.post(f"/api/notifications/{record_ids[0]}/read", headers={"Origin": "https://evil.invalid"}).status_code == 403
        assert client.post(f"/api/notifications/{record_ids[0]}/read").json()["unread_count"] == 0
        assert client.get("/api/notifications?is_read=false").json()["total"] == 0
        assert client.post("/api/notifications/read-all").json()["unread_count"] == 0
        assert client.get("/api/notifications").json()["items"][0]["read_at"]
        with Session(engine) as session:
            assert session.get(Notification, record_ids[1]).is_read is False
    engine.dispose()
