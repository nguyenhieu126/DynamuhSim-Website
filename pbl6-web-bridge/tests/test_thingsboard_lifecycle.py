from jetson_bridge.telemetry import TelemetryCache
from jetson_bridge.runtime import start_thingsboard


def test_disabled_does_not_start_adapter(monkeypatch):
    monkeypatch.setenv("PBL6_THINGSBOARD_ENABLED", "false")
    assert start_thingsboard(TelemetryCache()) is None


def test_demo_does_not_start_inside_native_bridge(monkeypatch):
    monkeypatch.setenv("PBL6_THINGSBOARD_ENABLED", "true")
    monkeypatch.setenv("PBL6_THINGSBOARD_MODE", "demo")
    assert start_thingsboard(TelemetryCache()) is None


def test_live_bad_configuration_does_not_interrupt_bridge(monkeypatch):
    monkeypatch.setenv("PBL6_THINGSBOARD_ENABLED", "true")
    monkeypatch.setenv("PBL6_THINGSBOARD_MODE", "live")
    monkeypatch.delenv("PBL6_THINGSBOARD_ACCESS_TOKEN", raising=False)
    assert start_thingsboard(TelemetryCache()) is None


def test_live_uses_existing_cache_and_locked_rpc(monkeypatch):
    from unittest.mock import patch
    from jetson_bridge.runtime import stop_thingsboard

    monkeypatch.setenv("PBL6_THINGSBOARD_ENABLED", "true")
    monkeypatch.setenv("PBL6_THINGSBOARD_MODE", "live")
    monkeypatch.setenv("PBL6_THINGSBOARD_ACCESS_TOKEN", "test-only-token")
    monkeypatch.setenv("PBL6_THINGSBOARD_RPC_ENABLED", "true")
    cache = TelemetryCache()
    with patch("jetson_bridge.thingsboard.publisher.Adapter") as factory:
        adapter = start_thingsboard(cache)
        assert adapter is factory.return_value
        options = factory.call_args.kwargs
        assert options["snapshot"].__self__ is cache
        rpc = options["rpc"]
        assert not rpc.handle("1", {"method": "stopRobot"})["accepted"]
        assert not rpc.handle("2", {"method": "getControlState"})["control_enabled"]
        adapter.start.assert_called_once()
        stop_thingsboard(adapter)
        adapter.stop.assert_called_once()


def test_native_bridge_survives_adapter_start_failure(monkeypatch):
    from unittest.mock import patch

    monkeypatch.setenv("PBL6_THINGSBOARD_ENABLED", "true")
    monkeypatch.setenv("PBL6_THINGSBOARD_MODE", "live")
    monkeypatch.setenv("PBL6_THINGSBOARD_ACCESS_TOKEN", "test-only-token")
    with patch("jetson_bridge.thingsboard.publisher.Adapter", side_effect=RuntimeError):
        assert start_thingsboard(TelemetryCache()) is None
