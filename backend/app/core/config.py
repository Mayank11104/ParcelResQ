"""Environment-driven application configuration."""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables or backend/.env."""

    model_config = SettingsConfigDict(
        env_file=str(_BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "ParcelResQ"
    environment: str = "development"
    log_level: str = "INFO"

    # Database (must be provided via DATABASE_URL; no insecure fallback credentials)
    database_url: str | None = None

    def require_database_url(self) -> str:
        """Return configured DATABASE_URL or fail clearly when missing."""
        if not self.database_url:
            raise ValueError(
                "DATABASE_URL is not configured. Set an async PostgreSQL URL "
                "(e.g. postgresql+asyncpg://parcelresq:<password>@localhost:5432/parcelresq)."
            )
        return self.database_url

    # Dellivery TMS Sandbox integration
    dellivery_tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    dellivery_tms_api_key: SecretStr | None = None

    # ParcelResQ Perimeter Authentication (strictly separate from TMS keys; fail closed if unset)
    ops_api_key: SecretStr | None = None
    webhook_ingest_secret: SecretStr | None = None
    webhook_tms_api_key: SecretStr | None = None

    # Engineering safety cap (25 RPM) below the documented 30 RPM TMS ceiling
    tms_rate_limit_rpm: int = 25
    tms_rate_limit_window_seconds: float = 60.0
    tms_request_timeout_seconds: float = 15.0
    tms_max_retries: int = 4
    tms_retry_base_seconds: float = 0.5
    tms_retry_max_seconds: float = 8.0

    # Hackathon evaluation endpoint gate
    enable_eval_hooks: bool = False


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
