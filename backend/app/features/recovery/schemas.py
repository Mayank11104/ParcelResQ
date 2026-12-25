"""Pydantic v2 request and response schemas for Recovery Management APIs."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.shared.security import sanitize_optional_payment_link


class StrictRequestModel(BaseModel):
    """Base schema for caller-supplied request bodies forbidding unexpected fields."""

    model_config = ConfigDict(extra="forbid")


class RecoveryBaseRequest(StrictRequestModel):
    """Shared recovery request metadata for tenant-scoped operations."""

    awb: str = Field(min_length=1, max_length=64)
    ndr_case_id: UUID | None = None
    logical_id: str | None = Field(default=None, max_length=128)
    idempotency_key: str | None = Field(default=None, max_length=128)


class RecoveryReattemptRequest(RecoveryBaseRequest):
    """Schedule a delivery reattempt within IST today..+3 excluding Sundays."""

    date: str = Field(min_length=1, max_length=32)
    slot: str = Field(min_length=1, max_length=32)
    note: str = Field(default="", max_length=255)


class RecoveryAddressRequest(RecoveryBaseRequest):
    """Update delivery address after validating completeness and pincode serviceability."""

    line1: str = Field(min_length=1, max_length=255)
    landmark: str = Field(min_length=1, max_length=255)
    pincode: str = Field(min_length=1, max_length=16)
    city: str | None = Field(default=None, max_length=100)


class RecoveryPrepaidRequest(RecoveryBaseRequest):
    """Switch a COD shipment to prepaid without unauthorized discounts."""


class RecoveryRtoRequest(RecoveryBaseRequest):
    """Confirm RTO for a refused or undeliverable shipment."""

    reason: str = Field(min_length=1, max_length=255)


class RecoveryOptOutRequest(RecoveryBaseRequest):
    """Register permanent customer opt-out (STOP)."""


class ReconcileOperationRequest(StrictRequestModel):
    """Optional caller-provided address payload if reconciling a crashed address op."""

    line1: str | None = Field(default=None, max_length=255)
    landmark: str | None = Field(default=None, max_length=255)
    pincode: str | None = Field(default=None, max_length=16)
    city: str | None = Field(default=None, max_length=100)


class TmsOperationResponse(BaseModel):
    """Public sanitized view of a durable tms_operations ledger record."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    awb: str
    ndr_case_id: UUID | None = None
    operation_type: str
    status: str
    idempotency_key: str
    request_payload: dict[str, Any]
    response_payload: dict[str, Any] | None = None
    payment_link: str | None = None
    attempt_count: int
    last_error_code: str | None = None
    last_error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    reconciled_at: datetime | None = None
    reconciliation_outcome: str | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("payment_link", mode="before")
    @classmethod
    def _validate_payment_link_output(cls, value: Any) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            return None
        return sanitize_optional_payment_link(value)

    @field_validator("response_payload", mode="before")
    @classmethod
    def _sanitize_response_payload_link(cls, value: Any) -> Any:
        if isinstance(value, dict) and "payment_link" in value:
            sanitized = dict(value)
            raw_link = sanitized.get("payment_link")
            sanitized["payment_link"] = (
                sanitize_optional_payment_link(raw_link)
                if isinstance(raw_link, str)
                else None
            )
            return sanitized
        return value


class TmsOperationListResponse(BaseModel):
    """Paginated response for GET /api/recovery/operations."""

    items: list[TmsOperationResponse]
    page: int
    per_page: int
    total: int
    total_pages: int
