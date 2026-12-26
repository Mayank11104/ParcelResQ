"""Typed internal service DTOs for operator and customer conversation views."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.features.conversations.models import Conversation, ConversationMessage, ConversationNote
from app.features.ndr.models import NdrCase, Shipment


class ConversationSummaryRecord(BaseModel):
    """Operator-safe conversation summary (excludes tokens and internal credentials)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    ndr_case_id: UUID | None
    shipment_id: UUID
    awb: str
    status: str
    human_takeover: bool
    assigned_operator: str | None
    taken_over_at: datetime | None
    preferred_language: str
    unread_operator_count: int
    last_message_preview: str | None
    last_message_at: datetime | None
    resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ConversationMessageRecord(BaseModel):
    """Serialized customer-visible conversation message record."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    conversation_id: UUID
    sender_role: str
    content: str
    language: str | None
    delivery_state: str
    idempotency_key: str | None
    created_at: datetime
    updated_at: datetime


class ConversationNoteRecord(BaseModel):
    """Operator-only internal team note record (never returned to customers)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    conversation_id: UUID
    note: str
    author_label: str | None
    created_at: datetime
    updated_at: datetime


class ConversationShipmentContextRecord(BaseModel):
    """PII-minimized shipment and NDR summary attached to operator details."""

    awb: str
    delivery_status: str
    ndr_reason_code: str | None
    attempt_no: int | None
    payment_mode: str
    cod_amount: int
    customer_display_name: str
    customer_phone_masked: str
    address_city: str
    address_pincode: str
    opted_out: bool


class ConversationDetailRecord(BaseModel):
    """Operator-facing conversation workspace aggregate including isolated notes."""

    conversation: ConversationSummaryRecord
    messages: list[ConversationMessageRecord]
    notes: list[ConversationNoteRecord]
    shipment_context: ConversationShipmentContextRecord | None = None


class ConversationListPage(BaseModel):
    """Paginated tenant-scoped operator conversation inbox page."""

    items: list[ConversationSummaryRecord]
    total: int
    page: int
    per_page: int


class CustomerChatMessageRecord(BaseModel):
    """Customer-safe message view without internal notes or backend keys."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    sender_role: str
    content: str
    language: str | None
    delivery_state: str
    created_at: datetime


class CustomerConversationView(BaseModel):
    """Strictly isolated customer-facing view with zero internal notes or staff metadata."""

    id: UUID
    awb: str
    status: str
    preferred_language: str
    messages: list[CustomerChatMessageRecord]


class InboundCustomerMessageResult(BaseModel):
    """Safe outcome DTO for inbound customer message handling and STOP suppression.

    Never leaks shipment details, phone numbers, tokens, or internal operator notes.
    """

    message: ConversationMessageRecord
    confirmation_message: ConversationMessageRecord | None = None
    confirmation_created: bool = False
    message_created: bool = True
    is_stop: bool = False
    suppressed: bool = False
    llm_allowed: bool = False
    opt_out_operation_id: UUID | None = None


class ConversationLeaseRecord(BaseModel):
    """Active lease token and monotonic fencing generation for a Conversation."""

    conversation_id: UUID
    lease_id: UUID
    lease_generation: int
    state_version: int
    expires_at: datetime
    workflow_stage: str


class PendingActionConfirmationRequest(BaseModel):
    """Strict confirmation payload bound to exact pending action version and fingerprint."""

    model_config = ConfigDict(extra="forbid")

    action_type: str = Field(..., min_length=1, max_length=32)
    expected_action_version: int = Field(..., ge=0)
    expected_action_fingerprint: str = Field(..., min_length=64, max_length=64)
    expected_state_version: int = Field(..., ge=0)
    canonical_payload: dict[str, object] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)
    logical_id: str | None = Field(default=None, max_length=128)


class ExecutionClaimRecord(BaseModel):
    """Committed Tx2 execution claim authorizing a single external TMS write."""

    conversation_id: UUID
    lease_generation: int
    state_version: int
    operation_id: UUID
    idempotency_key: str
    operation_type: str
    awb: str
    canonical_payload: dict[str, object] = Field(default_factory=dict)


class ConfirmedExecutionResult(BaseModel):
    """Outcome of a claimed confirmed recovery execution with fencing status."""

    operation_id: UUID
    operation_status: str
    idempotency_key: str
    fenced: bool = False
    conversation_updated: bool = False
    reconciliation_outcome: str | None = None
    payment_link: str | None = None
    error_code: str | None = None


def to_conversation_summary(conv: Conversation) -> ConversationSummaryRecord:
    return ConversationSummaryRecord.model_validate(conv)


def to_message_record(message: ConversationMessage) -> ConversationMessageRecord:
    return ConversationMessageRecord.model_validate(message)


def to_customer_message_record(
    message: ConversationMessage,
) -> CustomerChatMessageRecord:
    return CustomerChatMessageRecord.model_validate(message)


def to_note_record(note: ConversationNote) -> ConversationNoteRecord:
    return ConversationNoteRecord.model_validate(note)


def to_shipment_context(
    shipment: Shipment | None,
    ndr_case: NdrCase | None,
) -> ConversationShipmentContextRecord | None:
    if shipment is None:
        return None
    return ConversationShipmentContextRecord(
        awb=shipment.awb,
        delivery_status=shipment.delivery_status,
        ndr_reason_code=ndr_case.reason_code if ndr_case is not None else None,
        attempt_no=ndr_case.attempt_no if ndr_case is not None else None,
        payment_mode=shipment.payment_mode,
        cod_amount=shipment.cod_amount,
        customer_display_name=shipment.customer_display_name,
        customer_phone_masked=shipment.customer_phone_masked,
        address_city=shipment.address_city,
        address_pincode=shipment.address_pincode,
        opted_out=shipment.opted_out,
    )


# ----------------------------------------------------------------------
# Strict HTTP API Request & Response Schemas (Stage 4B.3A)
# ----------------------------------------------------------------------


class CreateConversationApiRequest(BaseModel):
    """Strict POST /api/conversations body accepting only NDR case reference."""

    model_config = ConfigDict(extra="forbid")

    ndr_case_id: UUID
    preferred_language: str | None = Field(default=None, min_length=2, max_length=16)


class CreateOperatorMessageApiRequest(BaseModel):
    """Strict POST /api/conversations/{id}/messages operator reply body."""

    model_config = ConfigDict(extra="forbid")

    content: str = Field(..., min_length=1, max_length=2000)
    language: str | None = Field(default=None, min_length=2, max_length=16)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class CreateInternalNoteApiRequest(BaseModel):
    """Strict POST /api/conversations/{id}/notes internal note body."""

    model_config = ConfigDict(extra="forbid")

    note: str = Field(..., min_length=1, max_length=2000)


class EmptyStrictApiRequest(BaseModel):
    """Strict empty body rejecting forged tenant or operator fields."""

    model_config = ConfigDict(extra="forbid")


class ConversationCreateApiResponse(ConversationSummaryRecord):
    """Response for POST /api/conversations distinguishing created vs reused."""

    created: bool


class ConversationDetailApiResponse(ConversationSummaryRecord):
    """Response for GET /api/conversations/{id} without internal notes or token hashes."""

    shipment_context: ConversationShipmentContextRecord | None = None


class ConversationListApiResponse(BaseModel):
    """Paginated response envelope for GET /api/conversations."""

    items: list[ConversationSummaryRecord]
    total: int
    page: int
    per_page: int
    total_pages: int


class OperatorMessageCreateApiResponse(ConversationMessageRecord):
    """Response for POST /api/conversations/{id}/messages attributed to authenticated operator."""

    created: bool
    attributed_operator_id: str
    attributed_operator_name: str


class ConversationMessageListApiResponse(BaseModel):
    """Paginated chronological messages response (strictly isolated from notes)."""

    items: list[ConversationMessageRecord]
    limit: int
    offset: int
    total: int
    has_more: bool


class ConversationNoteListApiResponse(BaseModel):
    """Paginated chronological internal notes response."""

    items: list[ConversationNoteRecord]
    limit: int
    offset: int
    total: int
    has_more: bool
