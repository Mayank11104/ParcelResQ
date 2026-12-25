"""SQLAlchemy 2.0 ORM models for Shipments and NDR cases."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class Shipment(Base):
    """Tenant-scoped shipment snapshot minimized for PII hygiene."""

    __tablename__ = "shipments"
    __table_args__ = (
        UniqueConstraint("tms_key_hash", "id", name="uq_shipments_tenant_id"),
        UniqueConstraint("tms_key_hash", "awb", name="uq_shipments_tenant_awb"),
        Index("ix_shipments_tenant_status", "tms_key_hash", "delivery_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tms_key_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    awb: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    brand: Mapped[str] = mapped_column(String(120), nullable=False)
    delivery_status: Mapped[str] = mapped_column(
        String(64), nullable=False, default="NDR"
    )
    payment_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    cod_amount: Mapped[int] = mapped_column(Integer, nullable=False)

    # Minimized customer/address attributes (no raw phone or raw street line1 stored)
    customer_display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    customer_phone_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    customer_phone_masked: Mapped[str] = mapped_column(String(32), nullable=False)
    address_city: Mapped[str] = mapped_column(String(100), nullable=False)
    address_pincode: Mapped[str] = mapped_column(String(12), nullable=False)
    address_landmark: Mapped[str | None] = mapped_column(String(255), nullable=True)

    items_summary: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    next_attempt_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    next_attempt_slot: Mapped[str | None] = mapped_column(String(20), nullable=True)
    opted_out: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    payment_link: Mapped[str | None] = mapped_column(String(255), nullable=True)

    last_synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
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

    ndr_cases: Mapped[list["NdrCase"]] = relationship(
        back_populates="shipment", cascade="all, delete-orphan"
    )


class NdrCase(Base):
    """Tenant-scoped Non-Delivery Report case linked to a Shipment."""

    __tablename__ = "ndr_cases"
    __table_args__ = (
        UniqueConstraint("tms_key_hash", "id", name="uq_ndr_cases_tenant_id"),
        UniqueConstraint("tms_key_hash", "ndr_id", name="uq_ndr_cases_tenant_ndr_id"),
        ForeignKeyConstraint(
            ["tms_key_hash", "shipment_id"],
            ["shipments.tms_key_hash", "shipments.id"],
            ondelete="CASCADE",
            name="fk_ndr_cases_tenant_shipment",
        ),
        Index(
            "ix_ndr_cases_tenant_filters",
            "tms_key_hash",
            "ndr_status",
            "reason_code",
            "preferred_language",
        ),
        Index("ix_ndr_cases_tenant_awb", "tms_key_hash", "awb"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    shipment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    tms_key_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    ndr_id: Mapped[str] = mapped_column(String(64), nullable=False)
    awb: Mapped[str] = mapped_column(String(64), nullable=False)
    reason_code: Mapped[str] = mapped_column(String(64), nullable=False)
    courier_remark: Mapped[str] = mapped_column(String(255), nullable=False)
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    attempted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    preferred_language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    ndr_status: Mapped[str] = mapped_column(String(32), nullable=False, default="open")
    ingestion_source: Mapped[str] = mapped_column(String(32), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    shipment: Mapped[Shipment] = relationship(back_populates="ndr_cases")
