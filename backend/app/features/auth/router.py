"""FastAPI router for operator authentication endpoints."""

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.core.config import Settings, get_settings
from app.features.auth.dependencies import OperatorAuthContext, require_operator_auth
from app.features.auth.schemas import (
    OperatorLoginRequest,
    OperatorLoginResponse,
    OperatorLogoutResponse,
    OperatorProfileResponse,
)
from app.features.auth.security import AuthConfigurationError
from app.features.auth.service import (
    InvalidCredentialsError,
    OperatorAuthService,
    mask_tenant_scope,
)
from app.shared.dependencies import _reject_query_credentials
from app.shared.rate_limit import SlidingWindowRateLimiter, hash_rate_limit_subject

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["Authentication"])

# Single-process login abuse limits (valid for --workers 1 deployment)
_LOGIN_IP_LIMITER = SlidingWindowRateLimiter(max_requests=10, window_seconds=300.0)
_LOGIN_USER_LIMITER = SlidingWindowRateLimiter(max_requests=5, window_seconds=300.0)


def reset_login_rate_limiters() -> None:
    """Clear login rate-limit state (intended strictly for isolated tests)."""
    _LOGIN_IP_LIMITER.reset()
    _LOGIN_USER_LIMITER.reset()


def _extract_client_ip(request: Request, settings: Settings) -> str:
    if settings.trust_proxy_headers:
        xff = request.headers.get("x-forwarded-for", "").strip()
        if xff:
            return xff.split(",")[0].strip()
    return request.client.host if request.client and request.client.host else "unknown"


def get_operator_auth_service() -> OperatorAuthService:
    """Dependency hook for operator authentication service."""
    return OperatorAuthService()


@router.post("/login", response_model=OperatorLoginResponse)
async def login_operator(
    request: Request,
    payload: OperatorLoginRequest,
    settings: Settings = Depends(get_settings),
    auth_service: OperatorAuthService = Depends(get_operator_auth_service),
) -> OperatorLoginResponse:
    """Authenticate configured demo operator credentials with IP/user rate limiting."""
    _reject_query_credentials(request)
    ip_hash = hash_rate_limit_subject(_extract_client_ip(request, settings))
    user_hash = hash_rate_limit_subject(payload.username)

    ip_ok, ip_retry = _LOGIN_IP_LIMITER.check_and_record(f"ip:{ip_hash}")
    user_ok, user_retry = _LOGIN_USER_LIMITER.check_and_record(f"user:{user_hash}")
    if not (ip_ok and user_ok):
        retry_after = max(ip_retry, user_retry, 1)
        logger.warning(
            "audit_event=operator_login_rate_limited ip_hash=%s user_hash=%s retry_after=%s",
            ip_hash,
            user_hash,
            retry_after,
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts. Please wait before trying again.",
            headers={"Retry-After": str(retry_after)},
        )

    try:
        res = auth_service.authenticate(
            settings,
            username=payload.username,
            password=payload.password,
        )
        logger.info(
            "audit_event=operator_login_success operator_id=%s ip_hash=%s",
            res.operator.operator_id,
            ip_hash,
        )
        return res
    except AuthConfigurationError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Operator authentication is not configured",
        )
    except InvalidCredentialsError:
        logger.warning(
            "audit_event=operator_login_failed ip_hash=%s user_hash=%s",
            ip_hash,
            user_hash,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )


@router.post("/logout", response_model=OperatorLogoutResponse)
async def logout_operator(
    operator: OperatorAuthContext = Depends(require_operator_auth),
    auth_service: OperatorAuthService = Depends(get_operator_auth_service),
) -> OperatorLogoutResponse:
    """Revoke active operator JWT immediately in the server JTI denylist."""
    return auth_service.build_logout_response(
        token_id=operator.token_id,
        expires_at=operator.expires_at,
        operator_id=operator.operator_id,
        tms_key_hash=operator.tms_key_hash,
    )


@router.get("/me", response_model=OperatorProfileResponse)
async def get_authenticated_operator(
    operator: OperatorAuthContext = Depends(require_operator_auth),
) -> OperatorProfileResponse:
    """Return authenticated operator identity and non-secret tenant scope."""
    return OperatorProfileResponse(
        authenticated=True,
        operator_id=operator.operator_id,
        username=operator.username,
        display_name=operator.display_name,
        tenant_scope=mask_tenant_scope(operator.tms_key_hash),
    )
