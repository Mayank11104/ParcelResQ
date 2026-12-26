"""Tenant-isolated async PostgreSQL repository for Shipments and NDR cases."""

from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.features.ndr.models import NdrCase, Shipment
from app.integrations.dellivery_tms.schemas import NdrEventItem, ShipmentDetail
from app.shared.security import (
    hash_phone,
    mask_display_name,
    mask_phone,
    validate_payment_link,
)

DEFAULT_UPSERT_CHUNK_SIZE = 500
MAX_SAFE_PG_QUERY_PARAMS = 30_000


def _compute_safe_chunk_size(
    *,
    requested_chunk_size: int,
    params_per_row: int,
    extra_params: int = 2,
    max_params: int = MAX_SAFE_PG_QUERY_PARAMS,
) -> int:
    """Clamp row chunk size so PostgreSQL/asyncpg bind arguments stay well below 32,767."""
    if requested_chunk_size < 1:
        raise ValueError("chunk_size must be >= 1")
    safe_by_params = max(1, (max_params - extra_params) // max(1, params_per_row))
    return min(requested_chunk_size, safe_by_params)


def _iter_chunks(items: list[Any], chunk_size: int) -> Iterator[list[Any]]:
    for idx in range(0, len(items), chunk_size):
        yield items[idx : idx + chunk_size]


def _parse_attempted_at(value: str) -> datetime:
    normalized = value.replace("Z", "+00:00")
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


async def upsert_ndr_batch(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    items: list[NdrEventItem],
    source: str,
    shipments_by_awb: dict[str, ShipmentDetail] | None = None,
    chunk_size: int = DEFAULT_UPSERT_CHUNK_SIZE,
) -> tuple[int, int]:
    """Atomically upsert Shipments and NdrCases in bounded chunks scoped to tms_key_hash.

    Returns (created_count, updated_count) for NDR cases.
    """
    if not items:
        return 0, 0
    if chunk_size < 1:
        raise ValueError("chunk_size must be >= 1")

    now = datetime.now(timezone.utc)
    shipments_map = shipments_by_awb or {}

    # Deduplicate incoming batch by ndr_id (last write wins inside same batch)
    deduped_items: dict[str, NdrEventItem] = {}
    for item in items:
        deduped_items[item.ndr_id] = item
    unique_items = list(deduped_items.values())

    # 1. Deduplicate and upsert unique shipments in bounded chunks (<= 32,767 asyncpg params)
    shipment_rows_by_awb: dict[str, dict] = {}
    for item in unique_items:
        detail = shipments_map.get(item.awb)
        shipment_rows_by_awb[item.awb] = {
            "tms_key_hash": tms_key_hash,
            "awb": item.awb,
            "brand": item.brand,
            "delivery_status": detail.status if detail is not None else "NDR",
            "payment_mode": detail.payment_mode if detail is not None else item.payment_mode,
            "cod_amount": (
                detail.cod_amount
                if detail is not None and detail.cod_amount is not None
                else item.cod_amount
            ),
            "customer_display_name": mask_display_name(item.customer.name),
            "customer_phone_hash": hash_phone(item.customer.phone),
            "customer_phone_masked": mask_phone(item.customer.phone),
            "address_city": detail.address.city if detail is not None else item.address.city,
            "address_pincode": (
                detail.address.pincode if detail is not None else item.address.pincode
            ),
            "address_landmark": (
                detail.address.landmark if detail is not None else item.address.landmark
            ),
            "items_summary": [it.model_dump() for it in item.items],
            "next_attempt_date": (
                detail.next_attempt.date
                if detail is not None and detail.next_attempt is not None
                else None
            ),
            "next_attempt_slot": (
                detail.next_attempt.slot
                if detail is not None and detail.next_attempt is not None
                else None
            ),
            "opted_out": detail.opted_out if detail is not None else False,
            "payment_link": (
                validate_payment_link(detail.payment_link)
                if detail is not None
                else None
            ),
            "last_synced_at": now,
        }

    shipment_rows_list = list(shipment_rows_by_awb.values())
    # +1 for SQLAlchemy's client-side UUID primary key default on INSERT
    shipment_params_per_row = len(shipment_rows_list[0]) + 1
    shipment_chunk_size = _compute_safe_chunk_size(
        requested_chunk_size=chunk_size,
        params_per_row=shipment_params_per_row,
    )

    awb_to_shipment_id: dict[str, UUID] = {}
    for shipment_chunk in _iter_chunks(shipment_rows_list, shipment_chunk_size):
        shipment_stmt = pg_insert(Shipment).values(shipment_chunk)
        update_fields: dict = {
            "brand": shipment_stmt.excluded.brand,
            "payment_mode": shipment_stmt.excluded.payment_mode,
            "cod_amount": shipment_stmt.excluded.cod_amount,
            "customer_display_name": shipment_stmt.excluded.customer_display_name,
            "customer_phone_hash": shipment_stmt.excluded.customer_phone_hash,
            "customer_phone_masked": shipment_stmt.excluded.customer_phone_masked,
            "address_city": shipment_stmt.excluded.address_city,
            "address_pincode": shipment_stmt.excluded.address_pincode,
            "items_summary": shipment_stmt.excluded.items_summary,
            "last_synced_at": shipment_stmt.excluded.last_synced_at,
            "updated_at": now,
        }
        if shipments_map:
            # Only overwrite shipment status/attempt/landmark/opt-out when hydrated from ShipmentDetail
            update_fields.update(
                {
                    "delivery_status": shipment_stmt.excluded.delivery_status,
                    "address_landmark": shipment_stmt.excluded.address_landmark,
                    "next_attempt_date": shipment_stmt.excluded.next_attempt_date,
                    "next_attempt_slot": shipment_stmt.excluded.next_attempt_slot,
                    # Monotonic opt-out preservation: local True must never reset to False on TMS sync lag
                    "opted_out": or_(
                        Shipment.opted_out,
                        shipment_stmt.excluded.opted_out,
                    ),
                    "payment_link": shipment_stmt.excluded.payment_link,
                }
            )

        shipment_stmt = shipment_stmt.on_conflict_do_update(
            constraint="uq_shipments_tenant_awb",
            set_=update_fields,
        ).returning(Shipment.awb, Shipment.id)

        shipment_result = await session.execute(shipment_stmt)
        for row in shipment_result.all():
            awb_to_shipment_id[row.awb] = row.id

    # 2. Check existing ndr_ids for this tenant in chunks to track created vs updated accurately
    ndr_ids = [item.ndr_id for item in unique_items]
    in_clause_chunk_size = _compute_safe_chunk_size(
        requested_chunk_size=chunk_size,
        params_per_row=1,
        extra_params=1,
    )
    existing_ndr_ids: set[str] = set()
    for ndr_id_chunk in _iter_chunks(ndr_ids, in_clause_chunk_size):
        existing_rows = await session.execute(
            select(NdrCase.ndr_id).where(
                NdrCase.tms_key_hash == tms_key_hash,
                NdrCase.ndr_id.in_(ndr_id_chunk),
            )
        )
        existing_ndr_ids.update(existing_rows.scalars().all())

    # 3. Upsert NDR cases scoped by (tms_key_hash, ndr_id) in bounded chunks
    ndr_values = [
        {
            "shipment_id": awb_to_shipment_id[item.awb],
            "tms_key_hash": tms_key_hash,
            "ndr_id": item.ndr_id,
            "awb": item.awb,
            "reason_code": item.reason_code,
            "courier_remark": item.courier_remark,
            "attempt_no": item.attempt_no,
            "attempted_at": _parse_attempted_at(item.attempted_at),
            "preferred_language": item.customer.preferred_language,
            "ndr_status": item.status or "open",
            "ingestion_source": source,
        }
        for item in unique_items
    ]

    ndr_params_per_row = len(ndr_values[0]) + 1
    ndr_chunk_size = _compute_safe_chunk_size(
        requested_chunk_size=chunk_size,
        params_per_row=ndr_params_per_row,
    )
    for ndr_chunk in _iter_chunks(ndr_values, ndr_chunk_size):
        ndr_stmt = pg_insert(NdrCase).values(ndr_chunk)
        ndr_stmt = ndr_stmt.on_conflict_do_update(
            constraint="uq_ndr_cases_tenant_ndr_id",
            set_={
                "shipment_id": ndr_stmt.excluded.shipment_id,
                "awb": ndr_stmt.excluded.awb,
                "reason_code": ndr_stmt.excluded.reason_code,
                "courier_remark": ndr_stmt.excluded.courier_remark,
                "attempt_no": ndr_stmt.excluded.attempt_no,
                "attempted_at": ndr_stmt.excluded.attempted_at,
                "preferred_language": ndr_stmt.excluded.preferred_language,
                "ndr_status": ndr_stmt.excluded.ndr_status,
                "updated_at": now,
            },
        )
        await session.execute(ndr_stmt)

    updated_count = len(existing_ndr_ids)
    created_count = len(unique_items) - updated_count
    return created_count, updated_count


async def list_ndr_cases(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    status: str | None = None,
    reason_code: str | None = None,
    language: str | None = None,
    awb: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    eligibility: str | None = None,
    recovery_status: str | None = None,
    max_ndr_age_hours: int = 72,
    page: int = 1,
    per_page: int = 20,
) -> tuple[list[NdrCase], int]:
    """List tenant-scoped NDR cases with server-side filtering and pagination."""
    from datetime import timedelta
    from app.features.conversations.models import Conversation
    from app.features.recovery.models import CustomerOptOut, TmsOperation

    conditions: list[Any] = [NdrCase.tms_key_hash == tms_key_hash]
    if status:
        conditions.append(NdrCase.ndr_status == status)
    if reason_code:
        conditions.append(NdrCase.reason_code == reason_code)
    if language is not None:
        if language.lower() in ("null", "none", "missing"):
            conditions.append(NdrCase.preferred_language.is_(None))
        else:
            conditions.append(NdrCase.preferred_language == language)
    if awb:
        conditions.append(NdrCase.awb == awb)
    if date_from is not None:
        conditions.append(NdrCase.attempted_at >= date_from)
    if date_to is not None:
        conditions.append(NdrCase.attempted_at <= date_to)

    if eligibility in ("eligible", "ineligible"):
        age_cutoff = datetime.now(timezone.utc) - timedelta(hours=max_ndr_age_hours)
        opt_out_subq = select(CustomerOptOut.customer_phone_hash).where(
            CustomerOptOut.tms_key_hash == tms_key_hash
        )
        eligible_ids = (
            select(NdrCase.id)
            .join(
                Shipment,
                (Shipment.tms_key_hash == NdrCase.tms_key_hash)
                & (Shipment.id == NdrCase.shipment_id),
            )
            .where(
                NdrCase.tms_key_hash == tms_key_hash,
                NdrCase.ndr_status == "open",
                NdrCase.attempted_at >= age_cutoff,
                Shipment.delivery_status == "NDR",
                Shipment.opted_out.is_(False),
                Shipment.customer_phone_hash.notin_(opt_out_subq),
            )
        )
        if eligibility == "eligible":
            conditions.append(NdrCase.id.in_(eligible_ids))
        else:
            conditions.append(NdrCase.id.notin_(eligible_ids))

    if recovery_status:
        rs = recovery_status.strip().lower()
        if rs == "uncontacted":
            contacted_case_ids = select(Conversation.ndr_case_id).where(
                Conversation.tms_key_hash == tms_key_hash,
                Conversation.ndr_case_id.is_not(None),
            )
            conditions.append(NdrCase.id.notin_(contacted_case_ids))
        else:
            matching_ship_ids = select(TmsOperation.shipment_id).where(
                TmsOperation.tms_key_hash == tms_key_hash,
                TmsOperation.status == recovery_status.strip().upper(),
            )
            conditions.append(NdrCase.shipment_id.in_(matching_ship_ids))

    count_stmt = select(func.count()).select_from(NdrCase).where(*conditions)
    total = int((await session.execute(count_stmt)).scalar_one())

    offset = (page - 1) * per_page
    data_stmt = (
        select(NdrCase)
        .options(selectinload(NdrCase.shipment))
        .where(*conditions)
        .order_by(NdrCase.attempted_at.desc(), NdrCase.ndr_id.asc())
        .offset(offset)
        .limit(per_page)
    )
    rows = list((await session.execute(data_stmt)).scalars().all())
    return rows, total


async def get_ndr_case_by_id(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    case_id: UUID,
) -> NdrCase | None:
    """Fetch a single NDR case strictly scoped by tenant tms_key_hash."""
    stmt = (
        select(NdrCase)
        .options(selectinload(NdrCase.shipment))
        .where(
            NdrCase.id == case_id,
            NdrCase.tms_key_hash == tms_key_hash,
        )
    )
    return (await session.execute(stmt)).scalar_one_or_none()
