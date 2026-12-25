"""SQLAlchemy 2.0 ORM models for tenant-isolated conversation persistence."""

import uuid
from datetime import datetime

from sqlalchemy import (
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
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

MAX_MESSAGE_CONTENT_LENGTH = 2000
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
    "failed",
)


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
            "delivery_state IN ('received', 'sending', 'sent', 'failed')",
            name="ck_conv_messages_delivery_state",
        ),
        CheckConstraint(
            "language IS NULL OR language IN ('en', 'hi', 'hinglish', 'ta')",
            name="ck_conv_messages_language_valid",
        ),
        CheckConstraint(
            f"char_length(content) >= 1 AND char_length(content) <= {MAX_MESSAGE_CONTENT_LENGTH}",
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
