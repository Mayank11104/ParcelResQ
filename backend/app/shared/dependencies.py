"""Shared FastAPI dependencies for Ops auth, webhook auth, tenant isolation, and TMS access."""

import logging
from dataclasses import dataclass, field

from fastapi import Depends, Header, HTTPException, Request, status
from pydantic import SecretStr

from app.core.config import Settings, get_settings
from app.integrations.dellivery_tms import DelliveryTMSClient
from app.shared.security import constant_time_equals, hash_api_key, mask_api_key

logger = logging.getLogger(__name__)

_AUTH_QUERY_PARAM_NAMES = frozenset(
    {
        "token",
        "webhook_token",
        "x_webhook_token",
        "ops_api_key",
        "x_ops_api_key",
        "api_key",
        "tms_api_key",
        "x_tms_api_key",
        "auth",
    }
)


@dataclass(frozen=True)
class OpsAuthContext:
    """Verified Operations caller principal."""

    authenticated: bool = True
    auth_scheme: str = "x-ops-api-key"


@dataclass(frozen=True)
class WebhookAuthContext:
    """Verified inbound webhook sender identity (via server-side ingestion token)."""

    authenticated: bool = True
    auth_scheme: str = "x-webhook-token"


@dataclass(frozen=True)
class TenantContext:
    """Tenant identity derived from a Dellivery TMS API key without exposing raw secrets."""

    tms_key_hash: str
    masked_key: str
    _api_key: SecretStr = field(repr=False)

    @property
    def raw_api_key(self) -> str:
        """Return raw API key strictly for outbound Dellivery TMS calls."""
        return self._api_key.get_secret_value()


def _reject_query_credentials(request: Request) -> None:
    if any(k.lower() in _AUTH_QUERY_PARAM_NAMES for k in request.query_params.keys()):
        logger.warning(
            "Authentication rejected (%s %s): credential query parameter is forbidden",
            request.method,
            request.url.path,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials must not be supplied in query parameters",
        )


def _extract_strict_bearer_token(authorization: str) -> str:
    parts = authorization.split(" ")
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1]:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed Authorization header; expected 'Bearer <token>'",
        )
    token = parts[1]
    if any(ch.isspace() for ch in token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed Authorization header",
        )
    return token


def require_ops_auth(
    request: Request,
    x_ops_api_key: str | None = Header(default=None, alias="X-Ops-API-Key"),
    settings: Settings = Depends(get_settings),
) -> OpsAuthContext:
    """Require valid Ops API key in X-Ops-API-Key header.

    Fails closed with HTTP 503 if server OPS_API_KEY is unconfigured.
    Never accepts TMS API keys or webhook secrets as Ops authorization.
    """
    expected = (
        settings.ops_api_key.get_secret_value().strip()
        if settings.ops_api_key is not None
        else ""
    )
    if not expected:
        logger.warning(
            "Ops access denied (%s %s): server OPS_API_KEY is not configured",
            request.method,
            request.url.path,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Ops authentication is not configured",
        )

    _reject_query_credentials(request)

    if x_ops_api_key is None:
        logger.warning(
            "Ops auth failed (%s %s): missing X-Ops-API-Key header",
            request.method,
            request.url.path,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Valid X-Ops-API-Key header is required",
            headers={"WWW-Authenticate": "X-Ops-API-Key"},
        )

    if (
        not x_ops_api_key
        or x_ops_api_key != x_ops_api_key.strip()
        or any(ch.isspace() for ch in x_ops_api_key)
    ):
        logger.warning(
            "Ops auth failed (%s %s): malformed X-Ops-API-Key header",
            request.method,
            request.url.path,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed X-Ops-API-Key header",
            headers={"WWW-Authenticate": "X-Ops-API-Key"},
        )

    if not constant_time_equals(x_ops_api_key, expected):
        logger.warning(
            "Ops auth failed (%s %s): invalid X-Ops-API-Key credentials",
            request.method,
            request.url.path,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Ops authentication credentials",
            headers={"WWW-Authenticate": "X-Ops-API-Key"},
        )

    return OpsAuthContext()


def require_webhook_auth(
    request: Request,
    x_webhook_token: str | None = Header(default=None, alias="X-Webhook-Token"),
    x_tms_api_key: str | None = Header(default=None, alias="X-TMS-API-Key"),
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> WebhookAuthContext:
    """Authenticate inbound TMS webhooks via dedicated X-Webhook-Token header.

    Fails closed with HTTP 503 if server WEBHOOK_INGEST_SECRET is unconfigured.
    Rejects query-parameter tokens, Ops credentials, and client-supplied tenant headers.
    """
    expected = (
        settings.webhook_ingest_secret.get_secret_value().strip()
        if settings.webhook_ingest_secret is not None
        else ""
    )
    if not expected:
        logger.warning(
            "Webhook denied (%s %s): server WEBHOOK_INGEST_SECRET is not configured",
            request.method,
            request.url.path,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Webhook authentication is not configured",
        )

    _reject_query_credentials(request)

    if x_webhook_token is None:
        logger.warning(
            "Webhook auth failed (%s %s): missing X-Webhook-Token header",
            request.method,
            request.url.path,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Valid X-Webhook-Token header is required",
        )

    if (
        not x_webhook_token
        or x_webhook_token != x_webhook_token.strip()
        or any(ch.isspace() for ch in x_webhook_token)
    ):
        logger.warning(
            "Webhook auth failed (%s %s): malformed X-Webhook-Token header",
            request.method,
            request.url.path,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed X-Webhook-Token header",
        )

    if not constant_time_equals(x_webhook_token, expected):
        logger.warning(
            "Webhook auth failed (%s %s): invalid X-Webhook-Token credentials",
            request.method,
            request.url.path,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid webhook authentication credentials",
        )

    # Webhook callers must not use webhook authentication to select arbitrary tenants.
    if x_tms_api_key is not None or authorization is not None:
        logger.warning(
            "Webhook rejected (%s %s): caller-supplied tenant/authorization headers forbidden",
            request.method,
            request.url.path,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Webhook callers cannot select or override TMS tenant credentials",
        )

    return WebhookAuthContext()


def get_tenant_context(
    _ops_auth: OpsAuthContext = Depends(require_ops_auth),
    x_tms_api_key: str | None = Header(default=None, alias="X-TMS-API-Key"),
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> TenantContext:
    """Resolve tenant identity strictly AFTER Ops authentication succeeds.

    Malformed tenant/Authorization headers are rejected immediately rather than
    falling back silently to the server-configured default TMS API key.
    """
    explicit_tms_key: str | None = None
    if x_tms_api_key is not None:
        if (
            not x_tms_api_key
            or x_tms_api_key != x_tms_api_key.strip()
            or any(ch.isspace() for ch in x_tms_api_key)
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Malformed X-TMS-API-Key header",
            )
        explicit_tms_key = x_tms_api_key

    bearer_token: str | None = None
    if authorization is not None:
        bearer_token = _extract_strict_bearer_token(authorization)

    if explicit_tms_key and bearer_token and explicit_tms_key != bearer_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Conflicting TMS credential headers supplied",
        )

    raw_key = explicit_tms_key or bearer_token
    if raw_key is None and settings.dellivery_tms_api_key is not None:
        configured = settings.dellivery_tms_api_key.get_secret_value().strip()
        if configured:
            raw_key = configured

    if not raw_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="TMS API key is required for tenant scoping",
        )

    return TenantContext(
        tms_key_hash=hash_api_key(raw_key),
        masked_key=mask_api_key(raw_key),
        _api_key=SecretStr(raw_key),
    )


def get_webhook_tenant_context(
    _webhook_auth: WebhookAuthContext = Depends(require_webhook_auth),
    settings: Settings = Depends(get_settings),
) -> TenantContext:
    """Resolve server-bound tenant identity strictly AFTER webhook authentication.

    Trust assumption: ParcelResQ binds webhook ingestion to one explicit server-side
    TMS tenant credential (`WEBHOOK_TMS_API_KEY` if set, else `DELLIVERY_TMS_API_KEY`).
    Client headers cannot switch or impersonate other tenants.
    """
    server_key = ""
    if settings.webhook_tms_api_key is not None:
        server_key = settings.webhook_tms_api_key.get_secret_value().strip()
    elif settings.dellivery_tms_api_key is not None:
        server_key = settings.dellivery_tms_api_key.get_secret_value().strip()

    if not server_key:
        logger.warning(
            "Webhook denied: no server-side webhook TMS tenant credential configured"
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Webhook tenant TMS credential is not configured",
        )

    return TenantContext(
        tms_key_hash=hash_api_key(server_key),
        masked_key=mask_api_key(server_key),
        _api_key=SecretStr(server_key),
    )


def get_tms_client(request: Request) -> DelliveryTMSClient:
    """Return the shared single-process DelliveryTMSClient attached to app state."""
    client: DelliveryTMSClient | None = getattr(request.app.state, "tms_client", None)
    if client is None:
        client = DelliveryTMSClient(settings=get_settings())
        request.app.state.tms_client = client
    return client
