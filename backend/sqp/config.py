"""Runtime configuration. Only what is needed to create and operate the workspace (W2)."""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    PRODUCTION = "production"
    DEMO = "demo"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SQP_", env_file=None, extra="ignore")

    environment: Environment
    database_url: str = Field(description="postgresql+psycopg://user:pass@host:5432/db")
    secret_key: SecretStr = Field(min_length=32, description="Session and token hashing key")
    encryption_key: SecretStr = Field(min_length=32, description="Integration credential encryption key")
    blob_path: str = "/data/blobs"
    frontend_dist: str | None = None

    # Cookies are Secure unless explicitly disabled for plain-HTTP local development.
    cookie_secure: bool = True
    allowed_origins: list[str] = Field(default_factory=list)
    # Mirrors uvicorn's --forwarded-allow-ips (set from the same variable) so the app can refuse "*".
    forwarded_allow_ips: str = "127.0.0.1"

    session_idle_minutes: int = 12 * 60
    session_absolute_hours: int = 7 * 24

    login_max_failures_per_account: int = 5
    login_max_failures_per_source: int = 20
    login_failure_window_minutes: int = 15
    login_lockout_minutes: int = 15

    # Safety limits for untrusted uploads (05 T5). Not workload caps.
    import_max_bytes: int = 50 * 1024 * 1024
    import_max_records: int = 200_000
    import_max_field_chars: int = 1_000_000
    # A historical upload may be an archive of many questionnaires; each entry still obeys the limits above.
    history_upload_max_bytes: int = 200 * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()  # populated from environment
