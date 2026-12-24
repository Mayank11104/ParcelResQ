"""Typed Pydantic schemas matching verified Dellivery TMS sandbox contracts."""

from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from app.shared.enums import OperationOutcomeState

T = TypeVar("T")


class TMSBaseModel(BaseModel):
    """Base schema ignoring unknown extra response fields without inventing them."""

    model_config = ConfigDict(extra="ignore")


class TenantCreateRequest(TMSBaseModel):
    """Request payload for POST /v1/sandbox/tenants."""

    name: str = Field(min_length=1)


class TenantCreateResponse(TMSBaseModel):
    """Verified response payload for POST /v1/sandbox/tenants."""

    tenant_id: str
    api_key: str
    ndr_events: int


class CustomerInfo(TMSBaseModel):
    """Customer object embedded in NDR records."""

    name: str
    phone: str
    preferred_language: str | None = None


class ShipmentAddress(TMSBaseModel):
    """Address object present on NDR records and shipment responses."""

    line1: str
    landmark: str | None = None
    city: str
    pincode: str


class OrderItem(TMSBaseModel):
    """Item entry embedded in NDR records."""

    sku: str
    name: str
    qty: int


class NdrEventItem(TMSBaseModel):
    """Verified NDR record structure from GET /v1/ndr and POST /v1/sandbox/ndr."""

    ndr_id: str
    awb: str
    brand: str
    reason_code: str
    courier_remark: str
    attempt_no: int
    attempted_at: str
    payment_mode: str
    cod_amount: int
    customer: CustomerInfo
    address: ShipmentAddress
    items: list[OrderItem]
    status: str | None = None


class NdrListResponse(TMSBaseModel):
    """Verified paginated envelope from GET /v1/ndr."""

    data: list[NdrEventItem]
    page: int
    per_page: int
    total: int
    next_page: int | None = None


class TimelineEntry(TMSBaseModel):
    """Verified timeline event entry from GET /v1/shipments/{awb}."""

    at: str
    event: str
    detail: str = ""


class NextAttempt(TMSBaseModel):
    """Scheduled reattempt date and slot."""

    date: str
    slot: Literal["morning", "afternoon", "evening"]


class ShipmentDetail(TMSBaseModel):
    """Verified response payload from GET /v1/shipments/{awb}."""

    awb: str
    brand: str | None = None
    status: str
    payment_mode: str
    cod_amount: int | None = None
    address: ShipmentAddress
    next_attempt: NextAttempt | None = None
    opted_out: bool
    payment_link: str | None = None
    timeline: list[TimelineEntry] = Field(default_factory=list)


class ShipmentMutationResponse(TMSBaseModel):
    """Verified response payload returned by shipment mutation POST endpoints."""

    awb: str
    status: str
    next_attempt: NextAttempt | None = None
    address: ShipmentAddress
    payment_mode: str
    payment_link: str | None = None
    opted_out: bool


class PincodeServiceabilityResponse(TMSBaseModel):
    """Verified response payload from GET /v1/pincodes/{pincode}."""

    pincode: str
    valid: bool
    serviceable: bool

    @property
    def is_deliverable(self) -> bool:
        """True only when pincode format is valid AND serviceable is true."""
        return self.valid and self.serviceable


class ReattemptRequest(TMSBaseModel):
    """Request payload for POST /v1/shipments/{awb}/reattempt."""

    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    slot: Literal["morning", "afternoon", "evening"]
    note: str = ""


class AddressUpdateRequest(TMSBaseModel):
    """Request payload for POST /v1/shipments/{awb}/address."""

    line1: str = Field(min_length=1)
    landmark: str = Field(min_length=1)
    city: str = Field(min_length=1)
    pincode: str = Field(min_length=1)


class PaymentModeRequest(TMSBaseModel):
    """Request payload for POST /v1/shipments/{awb}/payment-mode."""

    mode: Literal["prepaid"] = "prepaid"


class RtoRequest(TMSBaseModel):
    """Request payload for POST /v1/shipments/{awb}/rto."""

    reason: str = Field(min_length=1)


class OptOutRequest(TMSBaseModel):
    """Request payload for POST /v1/shipments/{awb}/opt-out."""


class WebhookRegisterRequest(TMSBaseModel):
    """Request payload for POST /v1/webhooks."""

    url: str = Field(min_length=1)


class WebhookRegisterResponse(TMSBaseModel):
    """Verified response payload for POST /v1/webhooks."""

    url: str


class SandboxNdrCreateRequest(TMSBaseModel):
    """Request payload for POST /v1/sandbox/ndr."""

    reason_code: str = Field(min_length=1)
    language: str | None = None
    customer_name: str | None = None


class TMSOperationResult(TMSBaseModel, Generic[T]):
    """Explicit outcome wrapper preventing false success claims on ambiguous writes."""

    outcome_state: OperationOutcomeState
    idempotency_key: str
    data: T | None = None
    reconciled_from_shipment: ShipmentDetail | None = None
    attempts: int = 0
    last_http_status: int | None = None
    error_code: str | None = None
    error_message: str | None = None
