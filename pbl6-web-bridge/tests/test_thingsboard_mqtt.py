import json
import ssl
from types import SimpleNamespace

import pytest

from jetson_bridge.thingsboard.config import Config
from jetson_bridge.thingsboard.mqtt_client import MqttClient
from jetson_bridge.thingsboard.publisher import Publisher, Adapter


def test_config_defaults_and_secret(monkeypatch):
    for name in ("ENABLED", "ACCESS_TOKEN", "MODE", "RPC_ENABLED"):
        monkeypatch.delenv(f"PBL6_THINGSBOARD_{name}", raising=False)
    cfg = Config.from_env()
    assert (cfg.enabled, cfg.mode, cfg.rpc_enabled, cfg.tls) == (False, "demo", False, True)
    monkeypatch.setenv("PBL6_THINGSBOARD_ENABLED", "true")
    with pytest.raises(ValueError, match="ACCESS_TOKEN"):
        Config.from_env()
    monkeypatch.setenv("PBL6_THINGSBOARD_ACCESS_TOKEN", "secret-token")
    assert "secret-token" not in repr(Config.from_env())


@pytest.mark.parametrize("name,value", [
    ("TLS", "false"), ("PORT", "0"), ("QOS", "0"), ("MODE", "bad"),
    ("PUBLISH_INTERVAL", "nan"), ("SYSTEM_INTERVAL", "0"),
    ("RPC_ENABLED", "bad"), ("LIVE_CONTROL_ENABLED", "true"),
])
def test_config_rejects_invalid_settings(monkeypatch, name, value):
    monkeypatch.setenv(f"PBL6_THINGSBOARD_{name}", value)
    with pytest.raises(ValueError):
        Config.from_env()


class FakeBrokerClient:
    def __init__(self):
        self.messages = []
        self.subscriptions = []
        self.publish_rc = 0
        self.connect_rc = 0
        self.reason = SimpleNamespace(is_failure=False)
        self.closed = False
        self.ack_pending = True

    def username_pw_set(self, username, password=None):
        self.credentials = username, password

    def tls_set_context(self, context):
        self.context = context

    def max_queued_messages_set(self, n):
        self.queue_limit = n

    def max_inflight_messages_set(self, n):
        self.inflight_limit = n

    def connect(self, host, port, keepalive):
        self.connection = host, port, keepalive
        return self.connect_rc

    def loop(self, timeout):
        if self.ack_pending:
            self.on_connect(self, None, None, self.reason, None)
            self.ack_pending = False
        return 0

    def subscribe(self, topic, qos):
        self.subscriptions.append((topic, qos))
        return (0, 1)

    def publish(self, topic, payload, qos, retain):
        self.messages.append((topic, json.loads(payload), qos, retain))
        return SimpleNamespace(rc=self.publish_rc)

    def disconnect(self):
        self.closed = True
        return 0


class FakeHandler:
    def __init__(self):
        self.requests = []
        self.disconnects = 0
        self.connects = 0

    def connect(self):
        self.connects += 1

    def handle(self, request_id, payload):
        self.requests.append((request_id, payload))
        return {"accepted": True}

    def disconnect(self):
        self.disconnects += 1


def test_tls_rpc_topic_and_retained_messages():
    broker = FakeBrokerClient()
    rpc = FakeHandler()
    config = Config(enabled=True, access_token="secret", rpc_enabled=True)
    client = MqttClient(config, rpc, client_factory=lambda: broker)
    client.open()
    client.poll()
    assert broker.context.verify_mode == ssl.CERT_REQUIRED
    assert broker.context.check_hostname
    assert broker.credentials == ("secret", None)
    assert broker.queue_limit > 0
    assert broker.subscriptions == [("v1/devices/me/rpc/request/+", 1)]
    assert rpc.connects == 1
    assert client.publish_telemetry({"rpm_fl": -5})
    topic, envelope, qos, retain = broker.messages[-1]
    assert topic == "v1/devices/me/telemetry" and qos == 1 and not retain
    assert type(envelope["ts"]) is int and envelope["ts"] > 0
    assert envelope["values"] == {"rpm_fl": -5}
    message = SimpleNamespace(topic="v1/devices/me/rpc/request/42",
                              payload=b'{"method":"stopRobot"}', retain=True)
    broker.on_message(broker, None, message)
    assert not rpc.requests
    message.retain = False
    broker.on_message(broker, None, message)
    assert rpc.requests == [("42", {"method": "stopRobot"})]
    assert broker.messages[-1] == ("v1/devices/me/rpc/response/42", {"accepted": True}, 1, False)
    message.dup = True
    message.payload = b'{"method":"moveRobot"}'
    broker.on_message(broker, None, message)
    assert len(rpc.requests) == 1
    assert broker.messages[-1][1]["accepted"] is False
    message.payload = b'{"method":"stopRobot"}'
    broker.on_message(broker, None, message)
    assert len(rpc.requests) == 2
    message.dup = False
    message.payload = b'not JSON'
    broker.on_message(broker, None, message)
    assert broker.messages[-1][1]["accepted"] is False
    assert len(rpc.requests) == 2
    client.close()
    assert broker.closed and rpc.disconnects == 1


def test_publish_failure_does_not_queue_a_second_send():
    broker = FakeBrokerClient()
    client = MqttClient(Config(access_token="secret"), client_factory=lambda: broker)
    assert not client.publish_telemetry({"v": 1})
    client.open()
    client.poll()
    broker.publish_rc = 15
    assert not client.publish_telemetry({"v": 1})
    assert len(broker.messages) == 1
    client.close()


def test_auth_failure_does_not_subscribe_or_publish():
    broker = FakeBrokerClient()
    broker.reason.is_failure = True
    client = MqttClient(Config(access_token="secret", rpc_enabled=True),
                        FakeHandler(), client_factory=lambda: broker)
    client.open()
    assert not client.poll()
    assert not client.publish_telemetry({"a": 1})
    assert not broker.subscriptions
    client.close()


def test_reconnect_has_fresh_client_no_queued_replay():
    brokers = [FakeBrokerClient(), FakeBrokerClient()]
    rpc = FakeHandler()
    remaining = iter(brokers)
    client = MqttClient(Config(access_token="secret", rpc_enabled=True), rpc,
                        client_factory=lambda: next(remaining))
    client.open()
    client.poll()
    assert client.publish_telemetry({"rpm_fl": 1})
    client.close()
    client.open()
    client.poll()
    assert not brokers[1].messages
    assert rpc.disconnects == 1
    assert rpc.connects == 2
    client.close()


def test_publisher_independent_intervals_and_status_changes():
    current = {"data_source": "demo", "robot_online": True, "rpm_fl": 0}
    publisher = Publisher(Config(), lambda: current.copy(), lambda: {"jetson_cpu": 10},
                          mapper=lambda snap: snap)
    expected_initial = {"data_source": "demo", "robot_online": True, "rpm_fl": 0, "jetson_cpu": 10}
    assert publisher.payload(0) == expected_initial
    assert publisher.payload(0.5) == {}
    assert publisher.payload(1) == {"rpm_fl": 0}
    current["robot_online"] = False
    assert publisher.payload(2) == {"data_source": "demo", "robot_online": False, "rpm_fl": 0}
    assert publisher.payload(5) == {"rpm_fl": 0, "jetson_cpu": 10}
    assert publisher.payload(12) == {"data_source": "demo", "robot_online": False,
                                     "rpm_fl": 0, "jetson_cpu": 10}


def test_live_control_status_is_always_disabled():
    publisher = Publisher(Config(mode="live"), lambda: {}, lambda: {},
                          mapper=lambda snap: {"data_source": "live"},
                          control_state=lambda: {"control_enabled": True})
    assert publisher.payload(0)["control_enabled"] is False


def test_disabled_adapter_does_not_start_mqtt():
    def fail():
        pytest.fail("Disabled adapter attempted to create network client")
    adapter = Adapter(Config(), snapshot=lambda: None, client_factory=fail)
    adapter.start()
    adapter.stop()


def test_worker_recovers_tls_failure_and_shuts_down():
    import threading

    from jetson_bridge.telemetry import TelemetryCache

    class TlsFailure(FakeBrokerClient):
        def connect(self, host, port, keepalive):
            raise ssl.SSLCertVerificationError("credential must not appear")

    published = threading.Event()

    class RecordingBroker(FakeBrokerClient):
        def loop(self, timeout):
            threading.Event().wait(timeout)
            return super().loop(timeout)

        def publish(self, topic, payload, qos, retain):
            result = super().publish(topic, payload, qos, retain)
            published.set()
            return result

    first, second = TlsFailure(), RecordingBroker()
    brokers = iter([first, second])
    cfg = Config(enabled=True, access_token="secret", mode="live")
    adapter = Adapter(cfg, TelemetryCache().snapshot, system_metrics=lambda: {},
                      client_factory=lambda: next(brokers))
    adapter.start()
    try:
        assert published.wait(4), "Worker failed to reconnect"
        assert second.messages[0][0] == "v1/devices/me/telemetry"
        assert second.messages[0][1]["values"]["robot_online"] is False
        assert second.messages[0][1]["values"]["data_source"] == "live"
    finally:
        adapter.stop()
    assert first.closed and second.closed
    assert not adapter.thread.is_alive()


def test_publisher_rejects_wrong_source():
    publisher = Publisher(Config(mode="live"), lambda: {}, lambda: {},
                          mapper=lambda snap: {"data_source": "demo"})
    with pytest.raises(ValueError, match="source"):
        publisher.payload(0)


def test_demo_rpc_to_telemetry_and_reconnect_integration():
    from jetson_bridge.thingsboard.rpc_handler import RpcHandler
    from jetson_bridge.thingsboard.simulator import Simulator

    now = [100.0]
    clock = lambda: now[0]
    simulator = Simulator(clock=clock, wall=clock)
    rpc = RpcHandler(simulator, wall=clock, clock=clock)
    first, second = FakeBrokerClient(), FakeBrokerClient()
    brokers = iter((first, second))
    config = Config(enabled=True, access_token="test-only", rpc_enabled=True)
    adapter = Adapter(config, simulator.snapshot, rpc, simulator.system_metrics,
                      client_factory=lambda: next(brokers))
    transport = adapter.transport
    transport.open()
    transport.poll()
    initial = adapter.publisher.payload(now[0])
    assert initial["data_source"] == "demo"
    assert initial["actual_speed"] == 0
    assert initial["target_linear_speed"] == .3
    now[0] += .1
    request = SimpleNamespace(topic="v1/devices/me/rpc/request/1", retain=False, dup=False,
                              payload=json.dumps({"method": "moveRobot", "params": {
                                  "direction": "forward", "issuedAtMs": 100100,
                                  "expiresAtMs": 101100}}).encode())
    first.on_message(first, None, request)
    assert first.messages[-1][1]["accepted"]
    now[0] += .5
    adapter.publisher.reset()
    moving = adapter.publisher.payload(now[0])
    assert moving["actual_speed"] == pytest.approx(.3)
    assert moving["pose_x"] == pytest.approx(.15)
    assert moving["rpm_fl"] > 0
    transport.close()
    transport.open()
    transport.poll()
    second.on_message(second, None, request)
    assert second.messages[-1][1]["accepted"] is False
    adapter.publisher.reset()
    stopped = adapter.publisher.payload(now[0])
    assert stopped["actual_speed"] == stopped["rpm_fl"] == 0
    assert stopped["pose_x"] == pytest.approx(.15)
    transport.close()
