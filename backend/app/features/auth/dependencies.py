"""FastAPI authentication dependency for verified individual operators."""

from dataclasses import dataclass
from datetime import datetime
import logging

from fastapi import Depends, Header, HTTPException, Request, status

from app.core.config import Settings, get_settings
from app.features.auth.security import (
    AuthConfigurationError,
    AuthTenantBindingError,
    AuthTokenError,
    get_operator_revocation_store,
    validate_signing_secret,
    verify_operator_access_token,
)
from app.features.auth.service import resolve_operator_tenant_hash
from app.shared.dependencies import _extract_strict_bearer_token, _reject_query_credentials
from app.shared.security import constant_time_equals

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OperatorAuthContext:
    """Verified individual operator identity and immutable tenant binding from signed JWT."""

    operator_id: str
    username: str
    display_name: str
    tms_key_hash: str
    token_id: str
    expires_at: datetime
    authenticated: bool = True
    auth_scheme: str = "bearer-operator"


def require_operator_auth(
    request: Request,
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> OperatorAuthContext:
    """Authenticate an operator strictly via signed Bearer JWT.

    Fails closed (HTTP 503) if auth secret or tenant binding is misconfigured.
    Never accepts X-Ops-API-Key, X-TMS-API-Key, query parameters, or request body
    fields as operator identity or tenant override.
    """
    _reject_query_credentials(request)

    try:
        signing_secret = validate_signing_secret(
            settings.operator_auth_secret.get_secret_value()
            if settings.operator_auth_secret is not None
            else None
        )
        expected_tenant_hash = resolve_operator_tenant_hash(settings)
    except AuthConfigurationError:
        logger.warning(
            "Operator auth unavailable (%s %s): auth secret or tenant binding misconfigured",
            request.method,
            request.url.path,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Operator authentication is not configured",
        )

    if authorization is None:
        logger.warning(
            "Operator auth rejected (%s %s): missing Authorization header",
            request.method,
            request.url.path,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Operator bearer authentication is required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    bearer_token = _extract_strict_bearer_token(authorization)

    try:
        claims = verify_operator_access_token(
            bearer_token,
            signing_secret=signing_secret,
            expected_issuer=settings.operator_token_issuer,
            expected_audience=settings.operator_token_audience,
        )
    except AuthTenantBindingError:
        logger.warning(
            "Operator auth denied (%s %s): token carries invalid tenant binding claim",
            request.method,
            request.url.path,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Authenticated operator token has invalid tenant binding",
        )
    except AuthTokenError as exc:
        logger.warning(
            "Operator auth rejected (%s %s): invalid or expired bearer token",
            request.method,
            request.url.path,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        )

    if get_operator_revocation_store().is_revoked(claims.token_id):
        logger.warning(
            "Operator auth rejected (%s %s): token was revoked operator_id=%s",
            request.method,
            request.url.path,
            claims.operator_id,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Operator token has been revoked",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not constant_time_equals(claims.tms_key_hash, expected_tenant_hash):
        logger.warning(
            "Operator auth denied (%s %s): token tenant binding mismatch for operator_id=%s",
            request.method,
            request.url.path,
            claims.operator_id,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Operator token tenant binding does not permit access to this workspace",
        )

    return OperatorAuthContext(
        operator_id=claims.operator_id,
        username=claims.username,
        display_name=claims.display_name,
        tms_key_hash=claims.tms_key_hash,
        token_id=claims.token_id,
        expires_at=claims.expires_at,
    )
