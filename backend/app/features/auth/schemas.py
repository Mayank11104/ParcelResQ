"""Strict Pydantic request and response schemas for operator authentication."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class OperatorLoginRequest(BaseModel):
    """Strict operator login payload rejecting unrequested fields."""

    model_config = ConfigDict(extra="forbid")

    username: str = Field(..., min_length=1, max_length=120)
    password: str = Field(..., min_length=1, max_length=256)


class OperatorProfileResponse(BaseModel):
    """Tenant-safe authenticated operator profile (never returns hashes or TMS keys)."""

    authenticated: bool = True
    operator_id: str
    username: str
    display_name: str
    tenant_scope: str


class OperatorLoginResponse(BaseModel):
    """Response returned upon successful operator login."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    expires_at: datetime
    operator: OperatorProfileResponse


class OperatorLogoutResponse(BaseModel):
    """Explicit logout response documenting server JTI revocation or stateless expiry."""

    logged_out: bool = True
    immediate_revocation: bool = False
    revocation_mode: Literal["stateless_expiry", "server_jti_denylist"] = "stateless_expiry"
    detail: str
