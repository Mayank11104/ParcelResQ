"""Pydantic v2 API response schemas for NDR Management."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.shared.security import sanitize_optional_payment_link


class ShipmentSummaryResponse(BaseModel):
    """PII-minimized shipment details attached to an NDR case."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    awb: str
    brand: str
    delivery_status: str
    payment_mode: str
    cod_amount: int
    customer_display_name: str
    customer_phone_masked: str
    address_city: str
    address_pincode: str
    address_landmark: str | None = None
    items_summary: list[dict[str, Any]] = Field(default_factory=list)
    next_attempt_date: str | None = None
    next_attempt_slot: str | None = None
    opted_out: bool
    payment_link: str | None = None

    @field_validator("payment_link", mode="before")
    @classmethod
    def _sanitize_payment_link(cls, value: Any) -> str | None:
        if not isinstance(value, str):
            return None
        return sanitize_optional_payment_link(value)
    last_synced_at: datetime
    created_at: datetime
    updated_at: datetime


class NdrCaseSummaryResponse(BaseModel):
    """Consistent summary representation of a tenant-scoped NDR case."""

    id: UUID
    ndr_id: str
    awb: str
    brand: str
    reason_code: str
    courier_remark: str
    attempt_no: int
    attempted_at: datetime
    preferred_language: str | None = None
    ndr_status: str
    delivery_status: str
    payment_mode: str
    cod_amount: int
    address_city: str
    address_pincode: str
    ingestion_source: str
    opted_out: bool = False
    customer_display_name: str | None = None
    customer_phone_masked: str | None = None
    items_summary: list[dict[str, Any]] = Field(default_factory=list)
    eligibility_status: str | None = None
    eligibility_reason: str | None = None
    recovery_status: str | None = None
    conversation_id: UUID | None = None
    created_at: datetime
    updated_at: datetime


class NdrRecentOperationSummary(BaseModel):
    id: UUID
    operation_type: str
    status: str
    attempt_count: int
    last_error_code: str | None = None
    reconciliation_outcome: str | None = None
    updated_at: datetime


class NdrCaseDetailResponse(NdrCaseSummaryResponse):
    """Full NDR case detail response including minimized shipment metadata."""

    shipment: ShipmentSummaryResponse
    recent_operations: list[NdrRecentOperationSummary] = Field(default_factory=list)


class NdrCaseListResponse(BaseModel):
    """Paginated response envelope for GET /api/ndr."""

    items: list[NdrCaseSummaryResponse]
    page: int
    per_page: int
    total: int
    total_pages: int


class NdrPollSyncResponse(BaseModel):
    """Result summary for polling TMS NDR records."""

    fetched_count: int
    created_count: int
    updated_count: int
    status: str = "completed"


class WebhookIngestResponse(BaseModel):
    """Defensive response for POST /api/webhooks/tms."""

    accepted: bool
    authenticity_verified: bool = False
    awb: str
    hydrated_from_tms: bool
    created_count: int
    updated_count: int
