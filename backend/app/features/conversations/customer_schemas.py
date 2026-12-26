"""Strict customer-facing Pydantic DTOs (zero internal IDs, notes, keys, or raw PII)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.features.conversations.models import MAX_MESSAGE_CONTENT_LENGTH


class CustomerSessionIssueRequest(BaseModel):
    """Strict operator request to issue a short-lived customer chat session token."""

    model_config = ConfigDict(extra="forbid")

    ttl_seconds: int | None = Field(default=None, ge=300, le=259200)


class CustomerSessionIssueResponse(BaseModel):
    """Operator-only response returning the raw opaque token ONCE (never persisted)."""

    model_config = ConfigDict(extra="forbid")

    customer_token: str
    expires_at: datetime
    expires_in: int
    delivery_notice: str = (
        "Share this token securely with the customer. It is shown once and never stored in plaintext."
    )


class CustomerSessionRevokeResponse(BaseModel):
    """Operator confirmation that customer session token access was revoked."""

    model_config = ConfigDict(extra="forbid")

    revoked: bool = True


class CustomerSessionExchangeRequest(BaseModel):
    """Strict request exchanging an opaque token for a verified session summary."""

    model_config = ConfigDict(extra="forbid")

    token: str = Field(..., min_length=32, max_length=128)


class CustomerShipmentSafeSummary(BaseModel):
    """PII-minimized shipment summary safe for the verified parcel recipient."""

    model_config = ConfigDict(extra="forbid")

    reference_code: str
    city_and_pincode: str
    payment_summary: str
    delivery_summary: str
    next_attempt_summary: str | None = None


class CustomerPendingConfirmationView(BaseModel):
    """Non-PII pending action confirmation card returned for explicit customer approval."""

    model_config = ConfigDict(extra="forbid")

    action_type: Literal["reattempt", "address", "prepaid", "rto"]
    action_version: int = Field(..., ge=0)
    state_version: int = Field(..., ge=0)
    action_fingerprint: str = Field(..., min_length=64, max_length=64)
    expires_at: datetime
    summary_label: str
    payload_summary: dict[str, object]


class CustomerConversationContextResponse(BaseModel):
    """Customer-safe conversation view (zero internal UUIDs, tenant keys, or staff notes)."""

    model_config = ConfigDict(extra="forbid")

    status: str
    workflow_stage: str
    preferred_language: str
    human_takeover: bool
    expires_at: datetime
    shipment: CustomerShipmentSafeSummary | None = None
    pending_confirmation: CustomerPendingConfirmationView | None = None


class CustomerMessageView(BaseModel):
    """Single customer-visible message (strictly excludes notes & idempotency keys)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    sender_role: Literal["customer", "assistant", "operator", "system"]
    content: str
    language: str | None = None
    delivery_state: str
    created_at: datetime


class CustomerMessagesListResponse(BaseModel):
    """Bounded chronological customer message history."""

    model_config = ConfigDict(extra="forbid")

    items: list[CustomerMessageView]
    total: int
    limit: int
    offset: int
    has_more: bool


class CustomerMessageCreateRequest(BaseModel):
    """Strict inbound customer message body (never accepts tenant/identity overrides)."""

    model_config = ConfigDict(extra="forbid")

    content: str = Field(..., min_length=1, max_length=MAX_MESSAGE_CONTENT_LENGTH)
    language: Literal["en", "hi", "hinglish", "ta"] | None = None
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class CustomerMessageTurnResponse(BaseModel):
    """Customer-safe response after persisting and orchestrating one customer message."""

    model_config = ConfigDict(extra="forbid")

    outcome: str
    workflow_stage: str
    preferred_language: str
    human_takeover: bool
    is_stop: bool = False
    assistant_reply: str | None = None
    pending_confirmation: CustomerPendingConfirmationView | None = None
    notice: str | None = None
    duplicate: bool = False


class CustomerConfirmActionRequest(BaseModel):
    """Strict explicit customer confirmation bound to exact persisted pending action."""

    model_config = ConfigDict(extra="forbid")

    action_type: Literal["reattempt", "address", "prepaid", "rto"]
    expected_action_version: int = Field(..., ge=0)
    expected_action_fingerprint: str = Field(..., min_length=64, max_length=64)
    expected_state_version: int = Field(..., ge=0)
    canonical_payload: dict[str, object] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class CustomerConfirmActionResponse(BaseModel):
    """Honest customer-facing recovery confirmation status (never false success)."""

    model_config = ConfigDict(extra="forbid")

    outcome: Literal["confirmed", "pending_reconciliation", "failed_escalated"]
    message: str
    workflow_stage: str
    payment_link: str | None = None
