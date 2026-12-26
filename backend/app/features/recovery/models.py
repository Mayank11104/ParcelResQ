"""SQLAlchemy 2.0 ORM models for durable TMS operations and opt-out suppression."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.features.recovery.state_machine import OperationStatus


class TmsOperation(Base):
    """Durable, tenant-isolated outbox ledger for all Dellivery TMS write mutations."""

    __tablename__ = "tms_operations"
    __table_args__ = (
        UniqueConstraint("tms_key_hash", "id", name="uq_tms_operations_tenant_id"),
        UniqueConstraint(
            "tms_key_hash",
            "idempotency_key",
            name="uq_tms_operations_tenant_idempotency",
        ),
        ForeignKeyConstraint(
            ["tms_key_hash", "shipment_id"],
            ["shipments.tms_key_hash", "shipments.id"],
            ondelete="CASCADE",
            name="fk_tms_operations_tenant_shipment",
        ),
        ForeignKeyConstraint(
            ["tms_key_hash", "ndr_case_id"],
            ["ndr_cases.tms_key_hash", "ndr_cases.id"],
            ondelete="SET NULL (ndr_case_id)",
            name="fk_tms_operations_tenant_ndr_case",
        ),
        Index("ix_tms_operations_tenant_awb", "tms_key_hash", "awb"),
        Index("ix_tms_operations_tenant_status", "tms_key_hash", "status"),
        Index("ix_tms_operations_type_created", "operation_type", "created_at"),
        Index(
            "ix_tms_operations_pending_dispatch",
            "status",
            "operation_type",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tms_key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    shipment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    awb: Mapped[str] = mapped_column(String(64), nullable=False)
    ndr_case_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    operation_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(40), nullable=False, default=OperationStatus.PENDING.value
    )
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    request_payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    response_payload: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB, nullable=True
    )
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reconciled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Durable backoff timestamp for Phase 2 retry/reconciliation discovery
    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reconciliation_outcome: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )
    audit_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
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


class CustomerOptOut(Base):
    """Persistent, tenant-isolated customer opt-out suppression ledger."""

    __tablename__ = "customer_opt_outs"
    __table_args__ = (
        UniqueConstraint(
            "tms_key_hash",
            "customer_phone_hash",
            name="uq_opt_outs_tenant_phone",
        ),
        ForeignKeyConstraint(
            ["tms_key_hash", "tms_operation_id"],
            ["tms_operations.tms_key_hash", "tms_operations.id"],
            ondelete="RESTRICT",
            name="fk_opt_outs_tenant_operation",
        ),
        Index("ix_opt_outs_tenant_awb", "tms_key_hash", "awb"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tms_key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    customer_phone_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    awb: Mapped[str] = mapped_column(String(64), nullable=False)
    tms_operation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    opted_out_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
