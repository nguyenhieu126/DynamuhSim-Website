"""Saved places, robot rooms and quiet route stops."""
import json
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.api.auth import CurrentUser, require_user
from app.core.config import Settings
from app.db.models import Role
from app.main import create_app
from app.schemas.robot import Snapshot
from app.services.notification_runtime import NotificationRuntime
from app.services.providers import JetsonRosProvider
from jetson_bridge.service import create_app as bridge_app, serialize_snapshot
from jetson_bridge.telemetry import TelemetryCache
from starlette.requests import HTTPConnection
from test_control_resilience import NavBridge, control
from uuid import uuid4

ORIGIN = {"Origin": "http://localhost:8080"}
SPOT = {"name": "Phòng họp", "x": 1.5, "y": -2, "yaw": 90, "map": "240x160@0.05|0,0,0"}


@pytest.fixture
def web(tmp_path):
    app = create_app(Settings(_env_file=None, settings_file=tmp_path / "s.json", places_file=tmp_path / "data" / "places.json"))
    role = NS(value=Role.OPERATOR)

    def account(connection: HTTPConnection):
        return CurrentUser(id=uuid4(), email="a@example.com", full_name="Vận Hành", role=role.value)
    app.dependency_overrides[require_user] = account
    return TestClient(app, headers=ORIGIN), role, tmp_path / "data" / "places.json"


def test_places_are_shared_persisted_and_unique_per_map(web):
    client, role, path = web
    assert client.get("/api/places").json() == []
    created = client.post("/api/places", json={**SPOT, "name": "  Phòng   họp "})
    assert created.status_code == 201 and created.json()["name"] == "Phòng họp" and created.json()["createdBy"] == "Vận Hành"
    assert client.post("/api/places", json={**SPOT, "name": "PHÒNG HỌP"}).status_code == 409
    assert client.post("/api/places", json={**SPOT, "map": "another"}).status_code == 201  # Same name, other map.
    place = created.json()["id"]
    assert client.put(f"/api/places/{place}", json={"name": "Sảnh"}).json()["name"] == "Sảnh"
    assert "Sảnh" in path.read_text(encoding="utf-8")
    assert client.delete(f"/api/places/{place}").status_code == 204
    assert client.delete(f"/api/places/{place}").status_code == 404
    assert [item["map"] for item in client.get("/api/places").json()] == ["another"]


def test_viewers_read_but_cannot_change_and_bad_input_is_refused(web):
    client, role, _ = web
    for bad in ({"name": "   "}, {"name": "x" * 41}, {"x": 1000}, {"yaw": 400}, {"map": ""}, {"extra": 1}):
        assert client.post("/api/places", json={**SPOT, **bad}).status_code == 422
    assert client.post("/api/places", json=SPOT, headers={"Origin": "https://evil.invalid"}).status_code == 403
    role.value = Role.VIEWER
    assert client.get("/api/places").status_code == 200
    assert client.post("/api/places", json=SPOT).status_code == 403


def test_a_damaged_file_is_reported_and_never_overwritten(web):
    client, _, path = web
    path.parent.mkdir()
    path.write_text("{broken")
    assert client.get("/api/places").status_code == 503
    assert client.post("/api/places", json=SPOT).status_code == 503
    assert path.read_text() == "{broken"


def rooms_message(**changes):
    return NS(data=json.dumps({"map": "corridor.yaml", "frame_id": "map",
                               "rooms": {"101": {"x": 2.35, "y": 1.25, "yaw": 1.5708}}, **changes}))


def test_robot_rooms_reach_only_a_backend_that_asks_for_them(monkeypatch):
    cache = TelemetryCache()
    cache.ros_ok, cache.graph_at = True, cache.clock()
    cache.receive("rooms", rooms_message())
    room, = cache.snapshot().telemetry.rooms
    assert (room.name, room.x, room.y, room.yaw) == ("101", 2.35, 1.25, 90.0)
    assert "rooms" not in json.loads(serialize_snapshot(cache))["telemetry"]  # Older backends reject the field.
    jetson = TestClient(bridge_app(cache=cache, token="a" * 32), headers={"Authorization": "Bearer " + "a" * 32})
    provider = JetsonRosProvider(Settings(_env_file=None, robot_provider="jetson_ros", jetson_bridge_token="a" * 32))
    sent = {}

    def transport(url, parsed, path, method, payload, headers, timeout=None):
        sent.update(headers)
        reply = jetson.get(path, headers=headers)
        return reply.content, {}
    monkeypatch.setattr(provider, "_keepalive_request", transport)
    provider.poll()
    assert "rooms" in sent["X-PBL6-Features"].split(",")
    assert [item.name for item in provider.snapshot().telemetry.rooms] == ["101"]


@pytest.mark.parametrize("message", [
    NS(data="not json"), rooms_message(frame_id="odom"), rooms_message(rooms=[]),
    rooms_message(rooms={"101": {"x": None, "y": 1, "yaw": 0}}), rooms_message(rooms={"101": 5}),
])
def test_unusable_room_lists_are_dropped(message):
    cache = TelemetryCache()
    cache.ros_ok, cache.graph_at = True, cache.clock()
    cache.receive("rooms", message)
    assert cache.snapshot().telemetry.rooms == []


def test_route_stops_are_quiet_but_the_last_one_and_failures_are_reported():
    bridge = NavBridge()
    owner = control(bridge, lambda: 10.)
    owner.claim("s", "autonomous")
    owner.goal("s", NS(x=1., y=2., yaw=0., waypoint=True))
    assert bridge.calls[-1] == ("/navigation/goal", {"x": 1., "y": 2., "yaw": 0., "lease": "l" * 48})
    owner.goal("s", NS(x=3., y=2., yaw=0., waypoint=True))
    owner.goal("s", NS(x=5., y=2., yaw=0., waypoint=False))
    now = datetime.now(timezone.utc)
    done = lambda goal_id, x, status="SUCCEEDED": dict(goalId=goal_id * 32, startedAt=now, completedAt=now,
                                                       goal={"x": x, "y": 2, "yaw": 0}, status=status)
    snapshot = Snapshot.model_validate({**bridge.snapshot().model_dump(), "bridge": {"connected": True},
        "navigationCompletions": [done("a", 1), done("b", 3, "ABORTED"), done("c", 5)]})
    runtime = NotificationRuntime(None, NS(bridge=NS(cached=lambda: (snapshot, 0))), NS(robot_provider="jetson_ros"))
    runtime.control = owner
    with (patch("app.services.notification_runtime.record_goal_reached") as reached,
          patch("app.services.notification_runtime.record_goal_failed") as failed):
        runtime.ingest()
        runtime.ingest()
    assert [call.args[2].goalId[0] for call in reached.call_args_list] == ["c"]
    assert [call.args[2].goalId[0] for call in failed.call_args_list] == ["b"]
