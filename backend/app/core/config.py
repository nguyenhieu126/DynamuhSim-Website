import ipaddress
import json
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# Loopback plus RFC 1918 / unique-local ranges: the robot and backend share a LAN.
PRIVATE_NETWORKS = ("127.0.0.0/8", "::1/128", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PBL6_", env_file=".env", extra="ignore", hide_input_in_errors=True, populate_by_name=True)
    # False is for localhost HTTP only; enable for HTTPS deployments.
    auth_cookie_secure: bool = False
    public_web_url: str = "http://localhost:8080"
    email_provider: str = "brevo"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = Field(default="", repr=False, exclude=True)
    smtp_password: SecretStr | None = Field(default=None, repr=False, exclude=True)
    email_from: str = ""
    email_from_name: str = "PBL6"
    otp_pepper: SecretStr | None = Field(default=None, repr=False, exclude=True)
    data_mode: Literal["demo", "live"] = "demo"
    robot_provider: Literal["demo", "jetson_ros", "legacy_http"] = Field(default="demo", validation_alias=AliasChoices("ROBOT_PROVIDER", "PBL6_ROBOT_PROVIDER"))
    jetson_bridge_url: str = "http://127.0.0.1:8765"
    jetson_bridge_token: SecretStr = SecretStr("")
    bridge_timeout: float = Field(default=2.5, ge=.1, le=3)
    bridge_poll_interval: float = Field(default=.25, ge=.2, le=2)
    control_lease_ms: int = Field(default=800, ge=50, le=1000)
    auto_lease_ms: int = Field(default=3000, ge=500, le=10000)
    control_sensor_ttl_ms: int = Field(default=2000, ge=500, le=5000)
    # Network profile: NORMAL (stable LAN/Wi-Fi), LOW_BANDWIDTH (2.4 GHz hotspot / weak link),
    # AUTO (switch at runtime from measured poll RTT/failures). Explicit values below override it.
    network_profile: Literal["NORMAL", "LOW_BANDWIDTH", "AUTO"] = "NORMAL"
    telemetry_ws_hz: float | None = Field(default=None, ge=.5, le=5)
    camera_relay_fps: float | None = Field(default=None, ge=1, le=15)
    # Keep the last good bridge snapshot (marked DEGRADED, ages still growing) for this long
    # after poll failures before reporting OFFLINE. Control readiness still uses sensor ages.
    bridge_stale_after_s: float = Field(default=3., ge=1., le=10.)
    bridge_max_backoff_s: float = Field(default=2., ge=.5, le=10.)
    bridge_max_clock_skew_s: float = Field(default=5., ge=1., le=600.)
    bridge_grid_delta: bool = True
    stop_retry_window_s: float = Field(default=2.5, ge=.5, le=5.)
    # Concurrent backend->Jetson control requests (heartbeat/command). Zero-velocity commands bypass it.
    max_inflight_control: int = Field(default=4, ge=1, le=16)
    enable_live_control: bool = False
    enable_navigation: bool = False
    secure_cookies: bool = True
    robot_name: str = "PBL6-01"
    cors_origins: list[str] = [
        "http://localhost:8080", "http://127.0.0.1:8080",
        "http://localhost:5173", "http://127.0.0.1:5173",
    ]
    settings_file: Path = Path("data/demo-settings.json")
    # Named map positions shared by all operators; a file, so they work without the database.
    places_file: Path = Path("data/places.json")

    # Off: no goal photo, OCR, room notification or upload. Stored captures are kept untouched.
    room_recognition_enabled: bool = False
    # Room-number recognition: Jetson pushes one RGB JPEG per reached Nav2 goal.
    # The token is separate from the bridge token and never returned or logged.
    room_capture_token: SecretStr = Field(default=SecretStr(""), repr=False, exclude=True)
    room_capture_trusted_networks: Annotated[list[str], NoDecode] = list(PRIVATE_NETWORKS)
    # Reverse proxies (e.g. the frontend Nginx container) allowed to state the
    # client address in X-Forwarded-For. Empty means proxied uploads are refused.
    room_capture_trusted_proxies: Annotated[list[str], NoDecode] = []
    room_capture_max_bytes: int = Field(default=8 * 1024 * 1024, ge=64 * 1024, le=64 * 1024 * 1024)
    room_capture_max_pixels_side: int = Field(default=4096, ge=64, le=16384)
    room_capture_dir: Path = Path("data/room_captures")
    room_capture_retention_days: int = Field(default=30, ge=0, le=3650)
    room_ocr_model_dir: Path = Path("../models/room_ocr")
    room_ocr_preload: bool = False
    room_ocr_timeout_s: float = Field(default=120, ge=1, le=1800)
    room_ocr_device: Literal["auto", "cpu", "cuda"] = "auto"
    room_pattern: str = r"^E2\.[0-9]{3}$"
    room_allowed: Annotated[list[str], NoDecode] = []
    room_min_confidence: float = Field(default=0.7, ge=0, le=1)
    # Which room notifications are emailed: none (default), unverified, or all.
    room_notification_email: Literal["none", "unverified", "all"] = "none"

    @field_validator("room_capture_trusted_networks", "room_capture_trusted_proxies", "room_allowed", mode="before")
    @classmethod
    def split_list(cls, value):
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                value = json.loads(text)
            else:
                value = [item for item in (part.strip() for part in text.split(",")) if item]
        return value

    @field_validator("room_capture_trusted_networks", "room_capture_trusted_proxies")
    @classmethod
    def valid_networks(cls, value):
        return [str(ipaddress.ip_network(item, strict=False)) for item in value]

    @field_validator("room_allowed")
    @classmethod
    def canonical_rooms(cls, value):
        return sorted({item.strip().upper() for item in value if item.strip()})

    @field_validator("room_pattern", mode="before")
    @classmethod
    def valid_pattern(cls, value):
        value = value.strip() or r"^E2\.[0-9]{3}$"
        re.compile(value)
        return value

    # Optional so robot DEMO APIs do not depend on database availability.
    database_url: SecretStr | None = Field(default=None, repr=False, exclude=True)
    database_url_direct: SecretStr | None = Field(default=None, repr=False, exclude=True)

    @field_validator("telemetry_ws_hz", "camera_relay_fps", mode="before")
    @classmethod
    def empty_rate(cls, value):
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("network_profile", mode="before")
    @classmethod
    def profile_upper(cls, value):
        return value.strip().upper() if isinstance(value, str) and value.strip() else "NORMAL"

    @field_validator("database_url", "database_url_direct", mode="before")
    @classmethod
    def empty_database_url(cls, value):
        return None if value == "" else value
