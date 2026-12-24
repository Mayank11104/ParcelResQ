"""Shared FastAPI dependencies for tenant isolation and TMS client access."""

from dataclasses import dataclass, field

from fastapi import Depends, Header, HTTPException, Request, status
from pydantic import SecretStr

from app.core.config import Settings, get_settings
from app.integrations.dellivery_tms import DelliveryTMSClient
from app.shared.security import hash_api_key, mask_api_key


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


def get_tenant_context(
    x_tms_api_key: str | None = Header(default=None, alias="X-TMS-API-Key"),
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> TenantContext:
    """Resolve tenant identity from request credentials or configured default key."""
    raw_key: str | None = None
    if x_tms_api_key and x_tms_api_key.strip():
        raw_key = x_tms_api_key.strip()
    elif authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        if token:
            raw_key = token
    elif settings.dellivery_tms_api_key is not None:
        raw_key = settings.dellivery_tms_api_key.get_secret_value()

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


def get_tms_client(request: Request) -> DelliveryTMSClient:
    """Return the shared single-process DelliveryTMSClient attached to app state."""
    client: DelliveryTMSClient | None = getattr(request.app.state, "tms_client", None)
    if client is None:
        client = DelliveryTMSClient(settings=get_settings())
        request.app.state.tms_client = client
    return client
