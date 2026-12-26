"""Operator authentication business service and server-side tenant binding."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
import logging

from app.core.config import Settings
from app.features.auth.schemas import (
    OperatorLoginResponse,
    OperatorLogoutResponse,
    OperatorProfileResponse,
)
from app.features.auth.security import (
    AuthConfigurationError,
    create_operator_access_token,
    get_operator_revocation_store,
    hash_operator_password,
    is_valid_tenant_hash,
    validate_signing_secret,
    verify_operator_password,
)
from app.shared.security import constant_time_equals, hash_api_key

logger = logging.getLogger(__name__)

# Precomputed constant dummy hash so failed username checks still run scrypt
_DUMMY_SCRYPT_HASH = hash_operator_password(
    "dummy-timing-equalizer-password",
    salt=b"parcelresq_dummy",
)


class InvalidCredentialsError(Exception):
    """Raised when login username or password verification fails."""


@dataclass(frozen=True)
class ConfiguredDemoOperator:
    """Resolved server-side demo operator identity, password digest, and tenant hash."""

    operator_id: str
    username: str
    display_name: str
    password_hash: str
    tms_key_hash: str
    signing_secret: str
    issuer: str
    audience: str
    ttl_seconds: int


def mask_tenant_scope(tms_key_hash: str) -> str:
    """Return a non-secret tenant scope fingerprint for operator profile responses."""
    return f"tenant:{tms_key_hash[:8]}...{tms_key_hash[-4:]}"


def resolve_operator_tenant_hash(settings: Settings) -> str:
    """Resolve the server-enforced tenant binding hash for the configured operator."""
    if settings.demo_operator_tenant_key_hash is not None:
        explicit_hash = settings.demo_operator_tenant_key_hash.strip().lower()
        if not is_valid_tenant_hash(explicit_hash):
            raise AuthConfigurationError(
                "DEMO_OPERATOR_TENANT_KEY_HASH must be a 64-character SHA-256 hex digest"
            )
        return explicit_hash

    if settings.demo_operator_tms_api_key is not None:
        explicit_key = settings.demo_operator_tms_api_key.get_secret_value().strip()
        if explicit_key:
            return hash_api_key(explicit_key)

    if settings.dellivery_tms_api_key is not None:
        default_key = settings.dellivery_tms_api_key.get_secret_value().strip()
        if default_key:
            return hash_api_key(default_key)

    raise AuthConfigurationError(
        "Operator tenant binding is not configured on the server"
    )


def resolve_operator_config(settings: Settings) -> ConfiguredDemoOperator:
    """Validate and resolve all required server-side operator auth settings."""
    secret_raw = (
        settings.operator_auth_secret.get_secret_value()
        if settings.operator_auth_secret is not None
        else None
    )
    signing_secret = validate_signing_secret(secret_raw)

    username = (settings.demo_operator_username or "").strip()
    operator_id = (settings.demo_operator_id or "").strip()
    display_name = (settings.demo_operator_display_name or "").strip()
    password_hash = (
        settings.demo_operator_password_hash.get_secret_value().strip()
        if settings.demo_operator_password_hash is not None
        else ""
    )

    if not operator_id or not username or not display_name or not password_hash:
        raise AuthConfigurationError(
            "Demo operator authentication credentials are not configured"
        )

    if not (
        password_hash.startswith("scrypt$")
        or password_hash.startswith("pbkdf2_sha256$")
    ):
        raise AuthConfigurationError(
            "DEMO_OPERATOR_PASSWORD_HASH must be stored as a hashed scrypt or pbkdf2_sha256 digest"
        )

    tenant_hash = resolve_operator_tenant_hash(settings)
    ttl = settings.operator_token_ttl_seconds
    if ttl < 60:
        raise AuthConfigurationError("OPERATOR_TOKEN_TTL_SECONDS must be >= 60")

    return ConfiguredDemoOperator(
        operator_id=operator_id,
        username=username,
        display_name=display_name,
        password_hash=password_hash,
        tms_key_hash=tenant_hash,
        signing_secret=signing_secret,
        issuer=settings.operator_token_issuer,
        audience=settings.operator_token_audience,
        ttl_seconds=ttl,
    )


class OperatorAuthService:
    """Stateless operator authentication service with strict config fail-closed behavior."""

    def __init__(
        self,
        *,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))

    def authenticate(
        self,
        settings: Settings,
        *,
        username: str,
        password: str,
    ) -> OperatorLoginResponse:
        """Verify demo operator credentials and issue a signed, tenant-bound JWT."""
        cfg = resolve_operator_config(settings)

        username_match = constant_time_equals(username.strip(), cfg.username)
        # Always verify password hash to equalize timing even if username is unknown
        hash_to_check = cfg.password_hash if username_match else _DUMMY_SCRYPT_HASH
        password_match = verify_operator_password(password, hash_to_check)

        if not (username_match and password_match):
            logger.warning("Operator login failed: invalid credentials")
            raise InvalidCredentialsError("Invalid operator username or password")

        token, _issued_at, expires_at = create_operator_access_token(
            operator_id=cfg.operator_id,
            username=cfg.username,
            display_name=cfg.display_name,
            tms_key_hash=cfg.tms_key_hash,
            signing_secret=cfg.signing_secret,
            issuer=cfg.issuer,
            audience=cfg.audience,
            ttl_seconds=cfg.ttl_seconds,
            now_fn=self._now_fn,
        )

        logger.info(
            "Operator login succeeded operator_id=%s scope=%s",
            cfg.operator_id,
            mask_tenant_scope(cfg.tms_key_hash),
        )
        return OperatorLoginResponse(
            access_token=token,
            token_type="bearer",
            expires_in=cfg.ttl_seconds,
            expires_at=expires_at,
            operator=OperatorProfileResponse(
                authenticated=True,
                operator_id=cfg.operator_id,
                username=cfg.username,
                display_name=cfg.display_name,
                tenant_scope=mask_tenant_scope(cfg.tms_key_hash),
            ),
        )

    @staticmethod
    def build_logout_response(
        *,
        token_id: str | None = None,
        expires_at: datetime | None = None,
        operator_id: str | None = None,
        tms_key_hash: str | None = None,
    ) -> OperatorLogoutResponse:
        """Revoke active JWT JTI immediately in single-process denylist."""
        if token_id and expires_at is not None:
            get_operator_revocation_store().revoke(token_id, expires_at)
            logger.info(
                "audit_event=operator_logout operator_id=%s scope=%s revoked=true",
                operator_id or "unknown",
                mask_tenant_scope(tms_key_hash) if tms_key_hash else "unknown",
            )
            return OperatorLogoutResponse(
                logged_out=True,
                immediate_revocation=True,
                revocation_mode="server_jti_denylist",
                detail=(
                    "Operator token revoked immediately on this backend process "
                    "(single-process denylist; discard token on the client)."
                ),
            )
        return OperatorLogoutResponse(
            logged_out=True,
            immediate_revocation=False,
            revocation_mode="stateless_expiry",
            detail=(
                "Signed operator tokens are stateless; discard the bearer token on the client."
            ),
        )
