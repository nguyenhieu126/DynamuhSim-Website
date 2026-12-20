"""Single-connection MQTT transport, owned exclusively by the adapter worker."""
import json
import logging
import ssl
import time

LOG = logging.getLogger(__name__)
TELEMETRY_TOPIC = "v1/devices/me/telemetry"
RPC_REQUEST_PREFIX = "v1/devices/me/rpc/request/"
RPC_RESPONSE_PREFIX = "v1/devices/me/rpc/response/"


def _new_paho_client():
    # Import only when the enabled adapter actually starts.
    import paho.mqtt.client as mqtt

    return mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        protocol=mqtt.MQTTv311,
        clean_session=True,
        reconnect_on_failure=False,
    )


class MqttClient:
    def __init__(self, config, rpc=None, client_factory=None):
        self.config = config
        self.rpc = rpc if config.rpc_enabled else None
        self.client_factory = client_factory or _new_paho_client
        self.client = None
        self.connected = False
        self.failed = False
        self.connect_deadline = 0.0

    def open(self):
        # A new Paho instance discards any unacknowledged packets from the
        # previous transport. MQTT clean_session alone does not clear them.
        self.close()
        self.failed = False
        client = self.client_factory()
        self.client = client
        client.username_pw_set(self.config.access_token)
        client.tls_set_context(ssl.create_default_context())
        client.max_queued_messages_set(8)
        client.max_inflight_messages_set(4)
        client.connect_timeout = 4.0
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        client.on_subscribe = self._on_subscribe
        if client.connect(self.config.host, self.config.port, keepalive=15) != 0:
            raise ConnectionError("MQTT connection failed")
        self.connect_deadline = time.monotonic() + 5.0

    def poll(self, timeout=0.25):
        if self.client is None or self.failed:
            return False
        if self.client.loop(timeout=timeout) != 0:
            return False
        if not self.connected and time.monotonic() > self.connect_deadline:
            return False
        return not self.failed

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            LOG.warning("ThingsBoard connection rejected")
            self.failed = True
            return
        self.connected = True
        if self.rpc is not None:
            connect = getattr(self.rpc, "connect", None)
            if connect is not None:
                connect()
            result, _ = client.subscribe(RPC_REQUEST_PREFIX + "+", qos=self.config.qos)
            if result != 0:
                self.failed = True
        LOG.info("ThingsBoard MQTT connected")

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        self._mark_disconnected()
        self.failed = True

    def _on_subscribe(self, client, userdata, mid, reason_codes, properties):
        if any(code.is_failure for code in reason_codes):
            LOG.warning("ThingsBoard RPC subscription rejected")
            self.failed = True

    def _mark_disconnected(self):
        was_connected = self.connected
        self.connected = False
        if was_connected and self.rpc is not None:
            try:
                self.rpc.disconnect()
            except Exception:
                LOG.warning("ThingsBoard RPC disconnect handler failed")

    def _on_message(self, client, userdata, message):
        if (not self.connected or self.failed or self.rpc is None or message.retain
                or not message.topic.startswith(RPC_REQUEST_PREFIX)):
            return
        request_id = message.topic[len(RPC_REQUEST_PREFIX):]
        if not request_id or len(request_id) > 128 or any(c in request_id for c in "/+#"):
            return
        try:
            if len(message.payload) > 4096:
                raise ValueError("RPC too large")
            payload = json.loads(message.payload)
            if not isinstance(payload, dict):
                raise ValueError("RPC must be an object")
            if getattr(message, "dup", False) and payload.get("method") not in ("stopRobot", "getControlState"):
                response = {"accepted": False, "error": "Duplicate MQTT delivery"}
            else:
                response = self.rpc.handle(request_id, payload)
        except (ValueError, UnicodeError):
            response = {"accepted": False, "error": "Invalid RPC payload"}
        except Exception:
            LOG.warning("ThingsBoard RPC handler failed")
            response = {"accepted": False, "error": "RPC handler failed"}
        self._publish(RPC_RESPONSE_PREFIX + request_id, response)

    def _publish(self, topic, payload):
        if not self.connected or self.failed or self.client is None:
            return False
        try:
            body = json.dumps(payload, allow_nan=False, separators=(",", ":"))
            info = self.client.publish(topic, body, qos=self.config.qos, retain=False)
            if info.rc != 0:
                LOG.warning("ThingsBoard publish failed")
                self.failed = True
                return False
            return True
        except Exception:
            LOG.warning("ThingsBoard publish failed")
            self.failed = True
            return False

    def publish_telemetry(self, payload):
        # Timestamp the publication before it enters Paho's bounded QoS queue.
        return self._publish(TELEMETRY_TOPIC, {"ts": int(time.time() * 1000), "values": payload})

    def close(self):
        self._mark_disconnected()
        client, self.client = self.client, None
        if client is not None:
            try:
                client.disconnect()
            except Exception:
                LOG.warning("ThingsBoard disconnect failed")
