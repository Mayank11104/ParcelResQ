"""Pydantic v2 request and response schemas for Recovery Management APIs."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class RecoveryBaseRequest(BaseModel):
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


class ReconcileOperationRequest(BaseModel):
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


class TmsOperationListResponse(BaseModel):
    """Paginated response for GET /api/recovery/operations."""

    items: list[TmsOperationResponse]
    page: int
    per_page: int
    total: int
    total_pages: int
