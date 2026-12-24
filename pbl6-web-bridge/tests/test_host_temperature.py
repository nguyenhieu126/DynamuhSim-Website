"""Jetson temperature reaches the website snapshot."""
from fastapi.testclient import TestClient

from jetson_bridge import service
from jetson_bridge.telemetry import TelemetryCache


def zone(root, name, text):
    (root / name).mkdir()
    (root / name / "temp").write_text(text)


def test_hottest_plausible_zone_is_cached(tmp_path):
    zone(tmp_path, "thermal_zone0", "48500\n")
    zone(tmp_path, "thermal_zone1", "51250\n")
    zone(tmp_path, "thermal_zone2", "-256000\n")  # sensor powered down
    zone(tmp_path, "thermal_zone3", "")
    now = [0.]
    read = service.HostTemperature(str(tmp_path), clock=lambda: now[0])
    assert read() == 51.2
    (tmp_path / "thermal_zone1" / "temp").write_text("70000")
    assert read() == 51.2
    now[0] = 6
    assert read() == 70.0


def test_missing_sensors_report_nothing(tmp_path):
    assert service.HostTemperature(str(tmp_path))() is None


def test_snapshot_carries_the_temperature(monkeypatch):
    monkeypatch.setattr(service.HostTemperature, "read", lambda self: 52.5)
    client = TestClient(service.create_app(cache=TelemetryCache(), token="a" * 32))
    snapshot = client.get("/snapshot", headers={"Authorization": "Bearer " + "a" * 32}).json()
    assert snapshot["status"]["temperature"] == 52.5
