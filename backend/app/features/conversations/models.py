"""SQLAlchemy 2.0 ORM models for tenant-isolated conversation persistence."""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

MAX_MESSAGE_CONTENT_LENGTH = 2000
# Accommodates AES-256-GCM base64url envelope for up to 2,000 multibyte UTF-8 characters
# (~8 KB worst-case) while application validation strictly enforces MAX_MESSAGE_CONTENT_LENGTH.
MAX_STORED_MESSAGE_CONTENT_LENGTH = 12288
MAX_NOTE_LENGTH = 2000

CONVERSATION_STATUSES: tuple[str, ...] = (
    "active",
    "awaiting_customer",
    "awaiting_operator",
    "resolved",
)
SUPPORTED_LANGUAGES: tuple[str, ...] = ("en", "hi", "hinglish", "ta")
MESSAGE_SENDER_ROLES: tuple[str, ...] = (
    "customer",
    "assistant",
    "operator",
    "system",
)
MESSAGE_DELIVERY_STATES: tuple[str, ...] = (
    "received",
    "sending",
    "sent",
    "persisted",
    "accepted",
    "delivered",
    "read",
    "failed",
)
WORKFLOW_STAGES: tuple[str, ...] = (
    "initial",
    "collecting_details",
    "awaiting_confirmation",
    "executing",
    "awaiting_reconciliation",
    "completed_recovery",
    "escalated",
    "closed_opt_out",
    "closed_polite",
)
PENDING_ACTION_TYPES: tuple[str, ...] = (
    "reattempt",
    "address",
    "prepaid",
    "rto",
)
MAX_REMINDER_COUNT = 1


class Conversation(Base):
    """Tenant-isolated customer conversation thread linked to a Shipment and optional NDR case."""

    __tablename__ = "conversations"
    __table_args__ = (
        UniqueConstraint("tms_key_hash", "id", name="uq_conversations_tenant_id"),
        UniqueConstraint(
            "tms_key_hash", "ndr_case_id", name="uq_conversations_tenant_ndr_case"
        ),
        CheckConstraint(
            "unread_operator_count >= 0",
            name="ck_conversations_unread_non_negative",
        ),
        CheckConstraint(
            "status IN ('active', 'awaiting_customer', 'awaiting_operator', 'resolved')",
            name="ck_conversations_status_valid",
        ),
        CheckConstraint(
            "preferred_language IN ('en', 'hi', 'hinglish', 'ta')",
            name="ck_conversations_preferred_language_valid",
        ),
        CheckConstraint(
            "lease_generation >= 0",
            name="ck_conversations_lease_gen_non_negative",
        ),
        CheckConstraint(
            "state_version >= 0",
            name="ck_conversations_state_version_non_negative",
        ),
        CheckConstraint(
            "workflow_stage IN ("
            "'initial', 'collecting_details', 'awaiting_confirmation', "
            "'executing', 'awaiting_reconciliation', 'completed_recovery', "
            "'escalated', 'closed_opt_out', 'closed_polite'"
            ")",
            name="ck_conversations_workflow_stage_valid",
        ),
        CheckConstraint(
            "pending_action_version >= 0",
            name="ck_conversations_pending_action_ver_non_negative",
        ),
        CheckConstraint(
            "pending_action_type IS NULL OR "
            "pending_action_type IN ('reattempt', 'address', 'prepaid', 'rto')",
            name="ck_conversations_pending_action_type_valid",
        ),
        CheckConstraint(
            "clarification_count >= 0",
            name="ck_conversations_clarification_non_negative",
        ),
        CheckConstraint(
            f"reminder_count >= 0 AND reminder_count <= {MAX_REMINDER_COUNT}",
            name="ck_conversations_reminder_count_bounds",
        ),
        ForeignKeyConstraint(
            ["tms_key_hash", "shipment_id"],
            ["shipments.tms_key_hash", "shipments.id"],
            ondelete="RESTRICT",
            name="fk_conversations_tenant_shipment",
        ),
        ForeignKeyConstraint(
            ["tms_key_hash", "ndr_case_id"],
            ["ndr_cases.tms_key_hash", "ndr_cases.id"],
            ondelete="SET NULL (ndr_case_id)",
            name="fk_conversations_tenant_ndr_case",
        ),
        ForeignKeyConstraint(
            ["tms_key_hash", "active_tms_operation_id"],
            ["tms_operations.tms_key_hash", "tms_operations.id"],
            ondelete="SET NULL (active_tms_operation_id)",
            name="fk_conversations_tenant_active_tms_op",
        ),
        Index(
            "ix_conversations_tenant_activity",
            "tms_key_hash",
            "last_message_at",
            "created_at",
        ),
        Index(
            "ix_conversations_tenant_status_activity",
            "tms_key_hash",
            "status",
            "last_message_at",
            "created_at",
        ),
        Index(
            "ix_conversations_tenant_takeover",
            "tms_key_hash",
            "human_takeover",
            "last_message_at",
        ),
        Index("ix_conversations_tenant_shipment", "tms_key_hash", "shipment_id"),
        Index("ix_conversations_tenant_awb", "tms_key_hash", "awb"),
        Index(
            "uq_conversations_customer_token_hash",
            "customer_token_hash",
            unique=True,
            postgresql_where=text("customer_token_hash IS NOT NULL"),
        ),
        Index(
            "ix_conversations_lease_expiry",
            "processing_lease_expires_at",
            postgresql_where=text("processing_lease_id IS NOT NULL"),
        ),
        Index(
            "ix_conversations_reminder_due",
            "reminder_due_at",
            postgresql_where=text(
                "reminder_count = 0 AND reminder_due_at IS NOT NULL"
            ),
        ),
        Index(
            "ix_conversations_tenant_active_op",
            "tms_key_hash",
            "active_tms_operation_id",
            postgresql_where=text("active_tms_operation_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tms_key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    ndr_case_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    shipment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    awb: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="active",
        server_default=text("'active'"),
    )
    human_takeover: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
    )
    assigned_operator: Mapped[str | None] = mapped_column(String(120), nullable=True)
    taken_over_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    preferred_language: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="en",
        server_default=text("'en'"),
    )
    unread_operator_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    last_message_preview: Mapped[str | None] = mapped_column(String(200), nullable=True)
    last_message_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    customer_token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    customer_token_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Stage 5.2B Phase 1 orchestration, lease fencing, draft, reminder & op-link foundations
    processing_lease_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    lease_generation: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    processing_lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    state_version: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    workflow_stage: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
        default="initial",
        server_default=text("'initial'"),
    )
    pending_action_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    pending_action_type: Mapped[str | None] = mapped_column(
        String(32), nullable=True
    )
    pending_action_fingerprint: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )
    # Non-PII normalized slots only; raw addresses/phones must NEVER be placed here
    pending_action_payload: Mapped[dict[str, object] | None] = mapped_column(
        JSONB, nullable=True
    )
    # AES-256-GCM ciphertext only (key provisioned externally via ADDRESS_DRAFT_ENCRYPTION_KEY)
    pending_address_draft_ciphertext: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )
    pending_action_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    clarification_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    handoff_reason: Mapped[str | None] = mapped_column(String(120), nullable=True)
    reminder_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    reminder_due_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    next_reminder_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reminder_sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    active_tms_operation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    # Phase 6 legal/compliance hold preventing automated retention purging
    legal_hold: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class ConversationMessage(Base):
    """Customer-visible message stream scoped strictly to a tenant-owned Conversation."""

    __tablename__ = "conversation_messages"
    __table_args__ = (
        CheckConstraint(
            "sender_role IN ('customer', 'assistant', 'operator', 'system')",
            name="ck_conv_messages_sender_role",
        ),
        CheckConstraint(
            "delivery_state IN ("
            "'received', 'sending', 'sent', 'persisted', 'accepted', "
            "'delivered', 'read', 'failed'"
            ")",
            name="ck_conv_messages_delivery_state",
        ),
        CheckConstraint(
            "language IS NULL OR language IN ('en', 'hi', 'hinglish', 'ta')",
            name="ck_conv_messages_language_valid",
        ),
        CheckConstraint(
            f"char_length(content) >= 1 AND char_length(content) <= {MAX_STORED_MESSAGE_CONTENT_LENGTH}",
            name="ck_conv_messages_content_length",
        ),
        ForeignKeyConstraint(
            ["tms_key_hash", "conversation_id"],
            ["conversations.tms_key_hash", "conversations.id"],
            ondelete="CASCADE",
            name="fk_conv_messages_tenant_conversation",
        ),
        Index(
            "ix_conv_messages_tenant_conv_created",
            "tms_key_hash",
            "conversation_id",
            "created_at",
            "id",
        ),
        Index(
            "uq_conv_messages_tenant_conv_idempotency",
            "tms_key_hash",
            "conversation_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tms_key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    sender_role: Mapped[str] = mapped_column(String(24), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    delivery_state: Mapped[str] = mapped_column(String(24), nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class ConversationNote(Base):
    """Internal operator-only team notes isolated from customer-visible messages."""

    __tablename__ = "conversation_notes"
    __table_args__ = (
        CheckConstraint(
            f"char_length(note) >= 1 AND char_length(note) <= {MAX_NOTE_LENGTH}",
            name="ck_conv_notes_note_length",
        ),
        ForeignKeyConstraint(
            ["tms_key_hash", "conversation_id"],
            ["conversations.tms_key_hash", "conversations.id"],
            ondelete="CASCADE",
            name="fk_conv_notes_tenant_conversation",
        ),
        Index(
            "ix_conv_notes_tenant_conv_created",
            "tms_key_hash",
            "conversation_id",
            "created_at",
            "id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tms_key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    note: Mapped[str] = mapped_column(Text, nullable=False)
    author_label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
