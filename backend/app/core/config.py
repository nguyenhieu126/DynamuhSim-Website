from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PBL6_", env_file=".env", extra="ignore", hide_input_in_errors=True)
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
    robot_name: str = "PBL6-01"
    cors_origins: list[str] = [
        "http://localhost:8080", "http://127.0.0.1:8080",
        "http://localhost:5173", "http://127.0.0.1:5173",
    ]
    settings_file: Path = Path("data/demo-settings.json")

    # Optional so robot DEMO APIs do not depend on database availability.
    database_url: SecretStr | None = Field(default=None, repr=False, exclude=True)
    database_url_direct: SecretStr | None = Field(default=None, repr=False, exclude=True)

    @field_validator("database_url", "database_url_direct", mode="before")
    @classmethod
    def empty_database_url(cls, value):
        return None if value == "" else value
