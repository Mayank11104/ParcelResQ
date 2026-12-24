"""Tenant-isolated async PostgreSQL repository for Shipments and NDR cases."""

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.features.ndr.models import NdrCase, Shipment
from app.integrations.dellivery_tms.schemas import NdrEventItem, ShipmentDetail
from app.shared.security import hash_phone, mask_display_name, mask_phone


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
) -> tuple[int, int]:
    """Atomically upsert Shipments and NdrCases scoped to one tms_key_hash.

    Returns (created_count, updated_count) for NDR cases.
    """
    if not items:
        return 0, 0

    now = datetime.now(timezone.utc)
    shipments_map = shipments_by_awb or {}

    # Deduplicate incoming batch by ndr_id (last write wins inside same batch)
    deduped_items: dict[str, NdrEventItem] = {}
    for item in items:
        deduped_items[item.ndr_id] = item
    unique_items = list(deduped_items.values())

    # 1. Upsert unique shipments first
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
            "payment_link": detail.payment_link if detail is not None else None,
            "last_synced_at": now,
        }

    shipment_stmt = pg_insert(Shipment).values(list(shipment_rows_by_awb.values()))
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
                "opted_out": shipment_stmt.excluded.opted_out,
                "payment_link": shipment_stmt.excluded.payment_link,
            }
        )

    shipment_stmt = shipment_stmt.on_conflict_do_update(
        constraint="uq_shipments_tenant_awb",
        set_=update_fields,
    ).returning(Shipment.awb, Shipment.id)

    shipment_result = await session.execute(shipment_stmt)
    awb_to_shipment_id = {row.awb: row.id for row in shipment_result.all()}

    # 2. Check existing ndr_ids for this tenant to track created vs updated accurately
    ndr_ids = [item.ndr_id for item in unique_items]
    existing_rows = await session.execute(
        select(NdrCase.ndr_id).where(
            NdrCase.tms_key_hash == tms_key_hash,
            NdrCase.ndr_id.in_(ndr_ids),
        )
    )
    existing_ndr_ids = set(existing_rows.scalars().all())

    # 3. Upsert NDR cases scoped by (tms_key_hash, ndr_id)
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

    ndr_stmt = pg_insert(NdrCase).values(ndr_values)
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
    page: int = 1,
    per_page: int = 20,
) -> tuple[list[NdrCase], int]:
    """List tenant-scoped NDR cases with filtering and pagination."""
    conditions = [NdrCase.tms_key_hash == tms_key_hash]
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
