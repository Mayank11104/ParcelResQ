"""SQLAlchemy 2.0 ORM models for Stage 5.2B Phase 6 durable automation."""

import uuid
from datetime import datetime
from typing import Any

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

BACKFILL_JOB_STATUSES: tuple[str, ...] = (
    "pending",
    "running",
    "paused",
    "completed",
    "failed",
)
INGESTION_STATUSES: tuple[str, ...] = (
    "idle",
    "running",
    "completed",
    "partial",
    "failed",
)
ACTIVATION_DECISIONS: tuple[str, ...] = ("activated", "skipped", "rejected")
REMINDER_ATTEMPT_STATUSES: tuple[str, ...] = (
    "scheduled",
    "processing",
    "sent",
    "cancelled",
    "suppressed",
    "failed",
)


class NdrBackfillJob(Base):
    """Durable, resumable historical NDR backfill job checkpointed in PostgreSQL."""

    __tablename__ = "ndr_backfill_jobs"
    __table_args__ = (
        CheckConstraint(
            "per_page >= 1 AND per_page <= 50",
            name="ck_ndr_backfill_per_page_bounds",
        ),
        CheckConstraint(
            "status IN ('pending', 'running', 'paused', 'completed', 'failed')",
            name="ck_ndr_backfill_status_valid",
        ),
        CheckConstraint(
            "current_page >= 1",
            name="ck_ndr_backfill_current_page_positive",
        ),
        CheckConstraint(
            "last_completed_page >= 0",
            name="ck_ndr_backfill_last_page_non_negative",
        ),
        CheckConstraint(
            "records_discovered >= 0 AND records_imported >= 0 "
            "AND records_skipped >= 0 AND records_failed >= 0",
            name="ck_ndr_backfill_counts_non_negative",
        ),
        CheckConstraint(
            "lease_generation >= 0",
            name="ck_ndr_backfill_lease_gen_non_negative",
        ),
        Index(
            "uq_ndr_backfill_active_tenant_status",
            "tms_key_hash",
            "status_filter",
            unique=True,
            postgresql_where=text("status IN ('pending', 'running')"),
        ),
        Index("ix_ndr_backfill_tenant_created", "tms_key_hash", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tms_key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status_filter: Mapped[str] = mapped_column(
        String(32), nullable=False, default="open", server_default=text("'open'")
    )
    per_page: Mapped[int] = mapped_column(
        Integer, nullable=False, default=50, server_default=text("50")
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="pending",
        server_default=text("'pending'"),
    )
    current_page: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    last_completed_page: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    records_discovered: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    records_imported: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    records_skipped: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    records_failed: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    checkpoint_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    lease_owner: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    lease_generation: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    paused_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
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


class NdrIngestionState(Base):
    """Persistent checkpoint and lease state preventing overlapping NDR polls."""

    __tablename__ = "ndr_ingestion_state"
    __table_args__ = (
        UniqueConstraint(
            "tms_key_hash",
            "source_key",
            name="uq_ndr_ingestion_state_tenant_source",
        ),
        CheckConstraint(
            "last_status IN ('idle', 'running', 'completed', 'partial', 'failed')",
            name="ck_ndr_ingestion_status_valid",
        ),
        CheckConstraint(
            "last_page_checkpoint >= 1",
            name="ck_ndr_ingestion_page_positive",
        ),
        CheckConstraint(
            "lease_generation >= 0",
            name="ck_ndr_ingestion_lease_gen_non_negative",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tms_key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source_key: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="open_poll",
        server_default=text("'open_poll'"),
    )
    last_page_checkpoint: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    last_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="idle", server_default=text("'idle'")
    )
    last_fetched_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    last_created_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    last_updated_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    last_request_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    lease_owner: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    lease_generation: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_poll_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_poll_completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_success_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class RecoveryActivationDecision(Base):
    """Audit record explaining every NDR activation, skip, or rejection (no PII)."""

    __tablename__ = "recovery_activation_decisions"
    __table_args__ = (
        CheckConstraint(
            "decision IN ('activated', 'skipped', 'rejected')",
            name="ck_recovery_activation_decision_valid",
        ),
        ForeignKeyConstraint(
            ["tms_key_hash", "ndr_case_id"],
            ["ndr_cases.tms_key_hash", "ndr_cases.id"],
            ondelete="CASCADE",
            name="fk_recovery_activation_tenant_ndr",
        ),
        ForeignKeyConstraint(
            ["tms_key_hash", "shipment_id"],
            ["shipments.tms_key_hash", "shipments.id"],
            ondelete="CASCADE",
            name="fk_recovery_activation_tenant_shipment",
        ),
        ForeignKeyConstraint(
            ["tms_key_hash", "conversation_id"],
            ["conversations.tms_key_hash", "conversations.id"],
            ondelete="SET NULL (conversation_id)",
            name="fk_recovery_activation_tenant_conv",
        ),
        Index(
            "uq_recovery_activation_activated_case",
            "tms_key_hash",
            "ndr_case_id",
            unique=True,
            postgresql_where=text("decision = 'activated'"),
        ),
        Index(
            "ix_recovery_activation_tenant_decided",
            "tms_key_hash",
            "decision",
            "decided_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tms_key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    ndr_case_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    shipment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    decision: Mapped[str] = mapped_column(String(24), nullable=False)
    reason_code: Mapped[str] = mapped_column(String(64), nullable=False)
    reason_detail: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="manual_activation",
        server_default=text("'manual_activation'"),
    )
    ndr_age_hours: Mapped[int | None] = mapped_column(Integer, nullable=True)
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ConversationReminderAttempt(Base):
    """Durable single-bounded reminder ledger preventing duplicate follow-ups."""

    __tablename__ = "conversation_reminder_attempts"
    __table_args__ = (
        UniqueConstraint(
            "tms_key_hash",
            "conversation_id",
            "reminder_seq",
            name="uq_reminder_attempts_tenant_conv_seq",
        ),
        CheckConstraint(
            "reminder_seq = 1",
            name="ck_reminder_attempts_seq_bounded",
        ),
        CheckConstraint(
            "status IN ('scheduled', 'processing', 'sent', 'cancelled', 'suppressed', 'failed')",
            name="ck_reminder_attempts_status_valid",
        ),
        CheckConstraint(
            "attempt_count >= 0",
            name="ck_reminder_attempts_count_non_negative",
        ),
        ForeignKeyConstraint(
            ["tms_key_hash", "conversation_id"],
            ["conversations.tms_key_hash", "conversations.id"],
            ondelete="CASCADE",
            name="fk_reminder_attempts_tenant_conv",
        ),
        Index(
            "ix_reminder_attempts_tenant_status_due",
            "tms_key_hash",
            "status",
            "scheduled_for",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tms_key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    reminder_seq: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    scheduled_for: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="scheduled",
        server_default=text("'scheduled'"),
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    cancel_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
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


class AutomationControl(Base):
    """Persistent global/tenant kill switch pausing automated customer contact."""

    __tablename__ = "automation_controls"

    scope_key: Mapped[str] = mapped_column(String(80), primary_key=True)
    tms_key_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    automated_contact_paused: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    pause_reason: Mapped[str | None] = mapped_column(String(160), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class AutomationJobRun(Base):
    """Aggregate-only audit log for maintenance, polling, reminder, and backfill jobs."""

    __tablename__ = "automation_job_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'completed', 'partial', 'failed', 'stopped')",
            name="ck_automation_job_runs_status_valid",
        ),
        CheckConstraint(
            "processed_count >= 0 AND succeeded_count >= 0 "
            "AND skipped_count >= 0 AND failed_count >= 0",
            name="ck_automation_job_runs_counts_non_negative",
        ),
        Index("ix_automation_job_runs_type_started", "job_type", "started_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tms_key_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    job_type: Mapped[str] = mapped_column(String(48), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="running",
        server_default=text("'running'"),
    )
    processed_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    succeeded_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    skipped_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    failed_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    summary_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
