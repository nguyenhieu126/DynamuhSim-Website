from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import AliasChoices, Field, SecretStr


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PBL6_", env_file=".env", extra="ignore", populate_by_name=True)
    data_mode: Literal["demo", "live"] = "demo"
    robot_provider: Literal["demo", "jetson_ros", "legacy_http"] = Field(default="demo", validation_alias=AliasChoices("ROBOT_PROVIDER", "PBL6_ROBOT_PROVIDER"))
    jetson_bridge_url: str = "http://127.0.0.1:8765"
    jetson_bridge_token: SecretStr = SecretStr("")
    bridge_timeout: float = Field(default=.8, ge=.1, le=3)
    bridge_poll_interval: float = Field(default=.25, ge=.2, le=2)
    enable_live_control: bool = False
    enable_navigation: bool = False
    operator_key: SecretStr = SecretStr("")
    secure_cookies: bool = True
    robot_name: str = "PBL6-01"
    cors_origins: list[str] = [
        "http://localhost:8080", "http://127.0.0.1:8080",
        "http://localhost:5173", "http://127.0.0.1:5173",
    ]
    settings_file: Path = Path("data/demo-settings.json")
