"""Environment configuration. Device credentials must stay on the host."""
import math
import os
from dataclasses import dataclass, field


_PREFIX = "PBL6_THINGSBOARD_"


def _flag(name, default=False):
    value = os.getenv(_PREFIX + name, str(default)).strip().lower()
    if value not in ("true", "false"):
        raise ValueError(f"{_PREFIX}{name} must be true or false")
    return value == "true"


def _interval(name, default):
    value = float(os.getenv(_PREFIX + name, str(default)))
    if not math.isfinite(value) or not 0.1 <= value <= 3600:
        raise ValueError(f"{_PREFIX}{name} must be between 0.1 and 3600 seconds")
    return value


@dataclass(frozen=True)
class Config:
    enabled: bool = False
    mode: str = "demo"
    host: str = "mqtt.thingsboard.cloud"
    port: int = 8883
    access_token: str = field(default="", repr=False)
    tls: bool = True
    qos: int = 1
    publish_interval: float = 1.0
    system_interval: float = 5.0
    status_interval: float = 10.0
    media_enabled: bool = False
    media_interval: float = 10.0
    rpc_enabled: bool = False
    live_control_enabled: bool = False

    def __post_init__(self):
        if self.mode not in ("demo", "live"):
            raise ValueError(f"{_PREFIX}MODE must be demo or live")
        if not self.host or any(c.isspace() or c in "/:@" for c in self.host):
            raise ValueError(f"{_PREFIX}HOST must be a DNS hostname")
        if not 1 <= self.port <= 65535:
            raise ValueError(f"{_PREFIX}PORT is invalid")
        if self.enabled and not self.access_token.strip():
            raise ValueError(f"{_PREFIX}ACCESS_TOKEN is required")
        if not self.tls:
            raise ValueError(f"{_PREFIX}TLS must remain true")
        if self.qos != 1:
            raise ValueError(f"{_PREFIX}QOS must be 1")
        for name in ("publish_interval", "system_interval", "status_interval", "media_interval"):
            value = getattr(self, name)
            if not math.isfinite(value) or not 0.1 <= value <= 3600:
                raise ValueError(f"{_PREFIX}{name.upper()} must be between 0.1 and 3600 seconds")
        if self.live_control_enabled:
            raise ValueError(f"{_PREFIX}LIVE_CONTROL_ENABLED requires physical safety acceptance and is unavailable")

    @classmethod
    def from_env(cls):
        return cls(
            enabled=_flag("ENABLED"),
            mode=os.getenv(_PREFIX + "MODE", "demo").strip().lower(),
            host=os.getenv(_PREFIX + "HOST", "mqtt.thingsboard.cloud").strip(),
            port=int(os.getenv(_PREFIX + "PORT", "8883")),
            access_token=os.getenv(_PREFIX + "ACCESS_TOKEN", "").strip(),
            tls=_flag("TLS", True),
            qos=int(os.getenv(_PREFIX + "QOS", "1")),
            publish_interval=_interval("PUBLISH_INTERVAL", 1.0),
            system_interval=_interval("SYSTEM_INTERVAL", 5.0),
            status_interval=_interval("STATUS_INTERVAL", 10.0),
            media_enabled=_flag("MEDIA_ENABLED"),
            media_interval=_interval("MEDIA_INTERVAL", 10.0),
            rpc_enabled=_flag("RPC_ENABLED"),
            live_control_enabled=_flag("LIVE_CONTROL_ENABLED"),
        )
