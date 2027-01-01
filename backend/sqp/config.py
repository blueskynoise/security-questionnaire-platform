"""Runtime configuration. Only what is needed to create and operate the workspace (W2)."""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    PRODUCTION = "production"
    DEMO = "demo"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SQP_", env_file=None, extra="ignore")

    environment: Environment
    database_url: str = Field(description="postgresql+psycopg://user:pass@host:5432/db")

    @field_validator("setup_token", mode="before")
    @classmethod
    def _blank_token(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("database_url")
    @classmethod
    def _driver(cls, v: str) -> str:
        """Hosted providers (Railway, Heroku-style) hand out postgres:// or postgresql:// URLs; use the
        psycopg 3 driver for them."""
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v[len(prefix) :]
        return v

    secret_key: SecretStr = Field(min_length=32, description="Session and token hashing key")
    encryption_key: SecretStr = Field(min_length=32, description="Integration credential encryption key")
    setup_token: SecretStr | None = Field(
        default=None,
        min_length=24,
        description=(
            "One-time secret required to run first-run setup. Without it, setup is accepted only from a "
            "direct loopback connection, so a public deployment cannot be claimed by a visitor."
        ),
    )
    blob_path: str = "/data/blobs"
    # "postgres" keeps original files in the database (hosted deployments without a shared volume).
    blob_backend: Literal["filesystem", "postgres"] = "filesystem"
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

    # Real AI providers (M5). The ceiling caps the workspace's own spending limits; 0 disables paid calls.
    ai_spend_ceiling_usd: float = Field(25.0, ge=0)
    ai_request_timeout_seconds: float = Field(90.0, gt=0, le=600)
    ai_max_attempts: int = Field(2, ge=1, le=3)
    # A local, rule-based stand-in for a model (no network, no cost) for tests and offline walkthroughs.
    # It is not AI and its drafts say so. Off unless enabled.
    ai_deterministic_provider: bool = False

    # Semantic retrieval (D5, O5): knowledge is ranked by meaning with a local embedding model. Nothing
    # is sent anywhere. Off unless enabled; the model files are baked into the image.
    semantic_retrieval: bool = False
    embedding_model_path: str = "/app/models/bge-small-en-v1.5"

    # Safety limits for untrusted uploads (05 T5). Not workload caps.
    import_max_bytes: int = 50 * 1024 * 1024
    import_max_records: int = 200_000
    import_max_field_chars: int = 1_000_000
    # A historical upload may be an archive of many questionnaires; each entry still obeys the limits above.
    history_upload_max_bytes: int = 200 * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()  # populated from environment
