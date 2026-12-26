"""Environment-driven application configuration."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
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

    # Operator Authentication & Session Signing (strictly separate from OPS_API_KEY and TMS keys)
    operator_auth_secret: SecretStr | None = None
    operator_token_ttl_seconds: int = 3600
    operator_token_issuer: str = "parcelresq-api"
    operator_token_audience: str = "parcelresq-ops"
    demo_operator_id: str = "op-demo-1"
    demo_operator_username: str | None = None
    demo_operator_display_name: str = "Operations Lead"
    demo_operator_password_hash: SecretStr | None = None
    demo_operator_tms_api_key: SecretStr | None = None
    demo_operator_tenant_key_hash: str | None = None

    # Engineering safety cap (25 RPM) below the documented 30 RPM TMS ceiling
    tms_rate_limit_rpm: int = 25
    tms_rate_limit_window_seconds: float = 60.0
    tms_request_timeout_seconds: float = 15.0
    tms_max_retries: int = 4
    tms_retry_base_seconds: float = 0.5
    tms_retry_max_seconds: float = 8.0

    # Single-process durable TMS operation dispatcher (opt-in; never runs unexpectedly in dev/tests)
    tms_dispatcher_enabled: bool = False
    tms_dispatcher_interval_seconds: float = Field(default=15.0, ge=1.0, le=300.0)

    # Hackathon evaluation endpoint gate
    enable_eval_hooks: bool = False

    # Amazon Bedrock / AWS SDK integration (uses default AWS credential chain; no keys stored here)
    aws_region: str = "ap-south-1"
    aws_profile: str | None = None
    # Primary model: Moonshot AI Kimi K3.1 India-geographic inference profile (ap-south-1 + ap-south-2).
    # Note: India-geographic cross-region routing is NOT single-region ap-south-1 processing
    # and does not by itself establish full regulatory/contractual data-residency compliance.
    bedrock_model_id: str = "in.moonshotai.kimi-k3.1"
    bedrock_connect_timeout: int = Field(default=5, ge=1, le=60)
    bedrock_read_timeout: int = Field(default=30, ge=1, le=300)
    bedrock_max_attempts: int = Field(default=3, ge=1, le=10)
    bedrock_max_input_chars: int = Field(default=12000, ge=1, le=100000)
    # Bounded ceiling accommodating Kimi K3.1 reasoningContent tokens alongside strict JSON output.
    bedrock_max_output_tokens: int = Field(default=2048, ge=1, le=8192)
    # Fail closed by default: permits ONLY explicitly allowlisted India-geographic profiles
    # (`ap-south-1`, `ap-south-2`); blocks global.*, apac.*, unverified in.*, and unknown model IDs.
    bedrock_require_regional_residency: bool = True

    # Dedicated AES-256-GCM key for pending address drafts (32 bytes, base64/base64url/hex).
    # Must NEVER reuse JWT, database, OPS, webhook, or TMS secrets; fails closed when unset.
    address_draft_encryption_key: SecretStr | None = None

    # Dedicated AES-256-GCM key for conversation message bodies at rest (32 bytes).
    # Separate from ADDRESS_DRAFT_ENCRYPTION_KEY and all auth/DB/TMS secrets; fails closed on writes.
    message_encryption_key: SecretStr | None = None
    # Comma-separated previous 32-byte keys permitted strictly for decrypting rotated envelopes.
    message_encryption_previous_keys: SecretStr | None = None
    # Documented post-resolution retention period for encrypted conversation messages (days).
    message_retention_days: int = Field(default=90, ge=7, le=730)

    # Customer opaque access token TTL (default 24h, hard max 72h)
    customer_session_ttl_seconds: int = Field(default=86400, ge=300, le=259200)

    # Perimeter HTTP hardening (CORS allowlist default empty = zero wildcard cross-origin access)
    cors_allowed_origins: str = ""
    trust_proxy_headers: bool = False
    max_request_body_bytes: int = Field(default=65536, ge=4096, le=1048576)
    max_customer_request_body_bytes: int = Field(default=16384, ge=1024, le=65536)

    # Stage 5.2B Phase 4 orchestration bounds (confidence never authorizes TMS actions)
    orchestration_pending_action_ttl_seconds: int = Field(default=1800, ge=60, le=86400)
    orchestration_max_clarifications: int = Field(default=2, ge=1, le=5)
    orchestration_min_confidence: float = Field(default=0.70, ge=0.0, le=1.0)

    # Stage 5.2B Phase 6 automation controls (safe opt-in defaults; --workers 1 model)
    automated_contact_enabled: bool = False
    ndr_poller_enabled: bool = False
    ndr_poller_interval_seconds: float = Field(default=120.0, ge=10.0, le=3600.0)
    ndr_poller_max_pages_per_cycle: int = Field(default=5, ge=1, le=50)
    ndr_poller_per_page: int = Field(default=50, ge=1, le=50)
    reminder_worker_enabled: bool = False
    reminder_worker_interval_seconds: float = Field(default=60.0, ge=10.0, le=3600.0)
    reminder_delay_minutes: int = Field(default=120, ge=5, le=1440)
    reminder_handoff_after_minutes: int = Field(default=240, ge=15, le=2880)
    reminder_quiet_start_hour_ist: int = Field(default=9, ge=0, le=23)
    reminder_quiet_end_hour_ist: int = Field(default=21, ge=1, le=24)
    max_ndr_age_hours: int = Field(default=72, ge=1, le=720)
    max_contacts_per_tenant_per_day: int = Field(default=100, ge=0, le=10000)
    max_contacts_global_per_day: int = Field(default=250, ge=0, le=50000)
    maintenance_batch_size: int = Field(default=100, ge=1, le=500)
    webhook_rate_limit_rpm: int = Field(default=60, ge=1, le=600)

    @field_validator("aws_profile", mode="before")
    @classmethod
    def _normalize_optional_aws_profile(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
