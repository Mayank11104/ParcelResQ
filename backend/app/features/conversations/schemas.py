"""Typed internal service DTOs for operator and customer conversation views."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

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
