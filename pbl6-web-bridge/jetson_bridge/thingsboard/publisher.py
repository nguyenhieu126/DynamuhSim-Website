"""One isolated worker for latest-only telemetry, MQTT RPC and reconnect."""
import logging
import random
import threading
import time

from .mqtt_client import MqttClient

LOG = logging.getLogger(__name__)


class Publisher:
    """Coalesce due samples; never accumulate telemetry while disconnected."""

    def __init__(self, config, snapshot, system_metrics=None, mapper=None, control_state=None, media_provider=None):
        if mapper is None or system_metrics is None:
            from .telemetry_mapper import map_snapshot, read_system_metrics
            mapper = mapper or map_snapshot
            system_metrics = system_metrics or read_system_metrics
        self.config = config
        self.snapshot = snapshot
        self.mapper = mapper
        self.system_metrics = system_metrics
        self.control_state = control_state
        self.media_provider = media_provider
        self.reset()

    def reset(self):
        self.next_sensor = self.next_system = self.next_status = self.next_media = 0.0
        self.last_status = None

    def payload(self, now):
        result = {}
        snap = None
        if now >= self.next_sensor or now >= self.next_status:
            sensor_due = now >= self.next_sensor
            if sensor_due:
                self.next_sensor = now + self.config.publish_interval
            snap = self.snapshot()
            fields = self.mapper(snap)
            if fields.get("data_source") != self.config.mode:
                raise ValueError("Telemetry source does not match ThingsBoard mode")
            status = {}
            for key, value in fields.items():
                if key.endswith("_connected") or key in ("robot_online", "data_source"):
                    status[key] = value
                elif sensor_due:
                    result[key] = value
            if self.control_state is not None:
                status.update(self.control_state())
            if self.config.mode == "live":
                status["control_enabled"] = False
            if status != self.last_status or now >= self.next_status:
                result.update(status)
                self.last_status = status
                self.next_status = now + self.config.status_interval
        if now >= self.next_system:
            self.next_system = now + self.config.system_interval
            result.update(self.system_metrics())
        if self.config.media_enabled and self.media_provider is not None and now >= self.next_media:
            self.next_media = now + self.config.media_interval
            if snap is None:
                snap = self.snapshot()
            media = self.media_provider(snap)
            if media:
                result.update(media)
        return result


class Adapter:
    def __init__(self, config, snapshot, rpc=None, system_metrics=None,
                 control_state=None, client_factory=None, media_provider=None):
        self.config = config
        self.transport = MqttClient(config, rpc, client_factory)
        if control_state is None and rpc is not None:
            control_state = getattr(rpc, "control_state", None)
        self.publisher = Publisher(config, snapshot, system_metrics, control_state=control_state,
                                   media_provider=media_provider)
        self.stopped = threading.Event()
        self.thread = None

    def start(self):
        if not self.config.enabled or (self.thread is not None and self.thread.is_alive()):
            return
        self.stopped.clear()
        self.thread = threading.Thread(target=self.run, name="thingsboard", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopped.set()
        if self.thread is not None:
            self.thread.join(timeout=5.0)
            if self.thread.is_alive():
                LOG.warning("ThingsBoard worker is still closing")

    def run(self):
        backoff = 1.0
        while not self.stopped.is_set():
            try:
                self.transport.open()
                self.publisher.reset()
                connected_at = None
                while not self.stopped.is_set() and self.transport.poll():
                    if self.stopped.is_set():
                        break
                    if not self.transport.connected:
                        continue
                    now = time.monotonic()
                    if connected_at is None:
                        connected_at = now
                    elif now - connected_at >= 30.0:
                        backoff = 1.0
                    fields = self.publisher.payload(now)
                    if fields and not self.transport.publish_telemetry(fields):
                        break
            except Exception as error:
                # Do not expose exception messages: MQTT errors may include a
                # credential or a remote endpoint supplied by the operator.
                LOG.warning("ThingsBoard worker interrupted (%s)", type(error).__name__)
            finally:
                self.transport.close()
            if self.stopped.wait(backoff + random.uniform(0, backoff * 0.2)):
                break
            backoff = min(60.0, backoff * 2)
