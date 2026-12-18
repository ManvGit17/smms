"""Application settings, validated once at startup.

Values come from environment variables with the prefix SMMS_ (and from a local `.env`
file for development). A missing or weak value stops the app at startup with a message
naming the setting, instead of failing later in some request.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, StringConstraints, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

ACCESS_TOKEN_MINUTES = 10
REFRESH_TOKEN_DAYS = 14
RESET_LINK_MINUTES = 30
VERIFY_LINK_HOURS = 24
INVITE_LINK_DAYS = 7
MAX_UPLOAD_BYTES = 25 * 1024 * 1024

NonEmpty = Annotated[str, StringConstraints(min_length=1)]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SMMS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",  # .env also holds values read only by Docker Compose
    )

    # development: links that would be emailed are printed to the log.
    env: Literal["development", "production"] = "production"
    secret_key: SecretStr = Field(min_length=32)

    db_host: str = "127.0.0.1"
    db_port: int = 5433
    db_user: NonEmpty
    db_password: SecretStr
    db_name: NonEmpty

    s3_endpoint: str = "http://127.0.0.1:8333"
    s3_access_key: NonEmpty
    s3_secret_key: SecretStr
    s3_bucket: str = "smms-media"

    # Where the web app lives; emailed links (verify, reset, invite) point here.
    public_url: str = "http://127.0.0.1:8000"
    # The built web interface (`pnpm build` in frontend/). Served by the API when it exists.
    frontend_dist: str = "frontend/dist"

    # --- publishing pipeline -----------------------------------------------------
    kafka_bootstrap: str = "127.0.0.1:9094"
    # Topics are named "<prefix>.publish.requested" and so on; tests use their own prefix.
    topic_prefix: str = "smms"
    redis_url: str = "redis://127.0.0.1:6379/0"
    # How often the scheduler looks for work.
    scheduler_interval_seconds: float = Field(default=5.0, gt=0)
    # A transient failure waits this long before attempt 2, 3, ... (the last value repeats).
    retry_backoff_seconds: list[int] = Field(default=[60, 300, 1800], min_length=1)
    # After this many attempts a target that keeps failing goes to the dead-letter topic.
    publish_max_attempts: int = Field(default=4, ge=1)
    # A target "publishing" for longer than this belongs to a worker that died.
    publish_lease_seconds: int = Field(default=120, ge=1)
    # A platform call that takes longer than this counts as a transient failure.
    publish_timeout_seconds: float = Field(default=30.0, gt=0)
    # Per (platform, account) token bucket: burst size and refill rate.
    rate_bucket_capacity: int = Field(default=5, ge=1)
    rate_bucket_refill_per_second: float = Field(default=1.0, gt=0)
    # Where API rate limits are counted: "memory" (one process) or "redis" (shared).
    rate_limit_backend: Literal["memory", "redis"] = "memory"

    # --- analytics collection ----------------------------------------------------
    metrics_collector_interval_seconds: float = Field(default=60.0, gt=0)
    metrics_max_age_days: int = Field(default=30, ge=1)
    analytics_quota_per_hour: int = Field(default=60, ge=1)
    analytics_export_async_threshold_days: int = Field(default=90, ge=1)

    # --- voice input & AI composer -----------------------------------------------
    # "browser" (Web Speech API, default), "whisper" (local CPU), or "fake" (tests).
    transcriber_provider: Literal["browser", "whisper", "fake"] = "browser"
    whisper_model: str = "tiny"
    max_audio_bytes: int = Field(default=25 * 1024 * 1024, ge=1024)
    max_audio_seconds: int = Field(default=120, ge=1)
    # Optional OpenAI-compatible endpoint (e.g. local Ollama). Off when unset.
    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    llm_model: str = "llama3.2"

    # --- observability -----------------------------------------------------------
    log_format: Literal["text", "json"] = "text"
    otel_service_name: str = "smms"
    otel_console: bool = False
    worker_health_port: int = Field(default=0, ge=0, le=65535)

    # --- platform OAuth & envelope encryption ------------------------------------
    token_key_id: str = "v1"
    token_encryption_key: SecretStr | None = None
    token_previous_keys: dict[str, str] = Field(default_factory=dict)
    mastodon_client_id: str | None = None
    mastodon_client_secret: SecretStr | None = None
    mastodon_default_instance: str = "https://mastodon.social"
    bluesky_pds_url: str = "https://bsky.social"
    token_refresh_interval_seconds: float = Field(default=60.0, gt=0)
    token_refresh_skew_seconds: int = Field(default=300, ge=30)

    # Browsers treat http://localhost as a secure context, so Secure cookies work locally.
    cookie_secure: bool = True
    rate_limit_enabled: bool = True

    @field_validator("secret_key")
    @classmethod
    def _secret_is_not_a_placeholder(cls, value: SecretStr) -> SecretStr:
        if len(set(value.get_secret_value())) < 8:
            raise ValueError("looks like a placeholder; use a random value")
        return value

    @property
    def is_development(self) -> bool:
        return self.env == "development"

    def database_url(self, database: str | None = None) -> URL:
        """Built from parts so special characters in the password are quoted correctly.
        The psycopg driver serves both the async app and the synchronous Alembic runs."""
        return URL.create(
            "postgresql+psycopg",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=database or self.db_name,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    """Tests change the environment, then call this."""
    get_settings.cache_clear()
