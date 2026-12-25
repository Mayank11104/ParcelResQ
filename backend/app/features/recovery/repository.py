"""Tenant-isolated async PostgreSQL repository for durable TMS operations."""

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import case, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.ndr.models import NdrCase, Shipment
from app.features.recovery.models import CustomerOptOut, TmsOperation
from app.features.recovery.state_machine import (
    OperationStatus,
    assert_valid_transition,
)
from app.integrations.dellivery_tms.schemas import ShipmentMutationResponse
from app.shared.security import redact_sensitive_text, validate_payment_link

MIN_STALE_IN_PROGRESS_SECONDS = 120


class RecoveryResourceNotFoundError(Exception):
    """Raised when a shipment, NDR case, or operation does not exist for this tenant."""


class IdempotencyConflictError(Exception):
    """Raised when an idempotency key is reused with a different request fingerprint."""


def compute_request_fingerprint(
    operation_type: str,
    awb: str,
    ndr_case_id: UUID | None,
    payload: dict[str, Any],
) -> str:
    """Compute a deterministic SHA-256 fingerprint for conflict detection."""
    canonical = json.dumps(
        {
            "operation_type": operation_type,
            "awb": awb,
            "ndr_case_id": str(ndr_case_id) if ndr_case_id else None,
            "payload": payload,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def sanitize_request_payload(
    operation_type: str, payload: dict[str, Any]
) -> dict[str, Any]:
    """Strip unnecessary customer street PII from stored request payloads."""
    sanitized = dict(payload)
    if operation_type == "address" and "line1" in sanitized:
        line1 = str(sanitized["line1"])
        sanitized["line1"] = f"[REDACTED_ADDRESS len={len(line1)}]"
    return sanitized


def sanitize_response_payload(
    response: ShipmentMutationResponse | None,
) -> dict[str, Any] | None:
    """Convert TMS mutation response to a PII- and URL-sanitized dict for persistence."""
    if response is None:
        return None
    dumped = response.model_dump()
    addr = dumped.get("address")
    if isinstance(addr, dict) and "line1" in addr:
        line1 = str(addr["line1"])
        addr["line1"] = f"[REDACTED_ADDRESS len={len(line1)}]"
    if "payment_link" in dumped and dumped["payment_link"] is not None:
        dumped["payment_link"] = validate_payment_link(dumped["payment_link"])
    return dumped


async def get_tenant_shipment(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    awb: str,
) -> Shipment | None:
    """Fetch a shipment strictly scoped by tenant tms_key_hash."""
    stmt = select(Shipment).where(
        Shipment.tms_key_hash == tms_key_hash,
        Shipment.awb == awb,
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def get_tenant_ndr_case(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    ndr_case_id: UUID,
    awb: str,
) -> NdrCase | None:
    """Fetch an NDR case verifying tenant ownership and matching AWB."""
    stmt = select(NdrCase).where(
        NdrCase.id == ndr_case_id,
        NdrCase.tms_key_hash == tms_key_hash,
        NdrCase.awb == awb,
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def is_customer_opted_out(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    customer_phone_hash: str,
) -> bool:
    """Check whether a customer's phone hash is suppressed for this tenant."""
    stmt = select(CustomerOptOut.id).where(
        CustomerOptOut.tms_key_hash == tms_key_hash,
        CustomerOptOut.customer_phone_hash == customer_phone_hash,
    )
    return (await session.execute(stmt)).scalar_one_or_none() is not None


async def get_operation_by_idempotency_key(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    idempotency_key: str,
) -> TmsOperation | None:
    """Look up an existing operation by tenant and idempotency key."""
    stmt = select(TmsOperation).where(
        TmsOperation.tms_key_hash == tms_key_hash,
        TmsOperation.idempotency_key == idempotency_key,
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def create_or_get_operation(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    shipment_id: UUID,
    awb: str,
    ndr_case_id: UUID | None,
    operation_type: str,
    idempotency_key: str,
    request_fingerprint: str,
    sanitized_request_payload: dict[str, Any],
    audit_metadata: dict[str, Any] | None = None,
) -> tuple[TmsOperation, bool]:
    """Persist a PENDING operation atomically or return an existing matching row.

    Raises IdempotencyConflictError if the same key already exists with a different
    request_fingerprint.
    """
    insert_stmt = (
        pg_insert(TmsOperation)
        .values(
            tms_key_hash=tms_key_hash,
            shipment_id=shipment_id,
            awb=awb,
            ndr_case_id=ndr_case_id,
            operation_type=operation_type,
            status=OperationStatus.PENDING.value,
            idempotency_key=idempotency_key,
            request_fingerprint=request_fingerprint,
            request_payload=sanitized_request_payload,
            attempt_count=0,
            audit_metadata=audit_metadata or {},
        )
        .on_conflict_do_nothing(constraint="uq_tms_operations_tenant_idempotency")
        .returning(TmsOperation.id)
    )
    inserted_id = (await session.execute(insert_stmt)).scalar_one_or_none()

    lock_stmt = (
        select(TmsOperation)
        .where(
            TmsOperation.tms_key_hash == tms_key_hash,
            TmsOperation.idempotency_key == idempotency_key,
        )
        .with_for_update()
    )
    operation = (await session.execute(lock_stmt)).scalar_one()

    if inserted_id is None and operation.request_fingerprint != request_fingerprint:
        raise IdempotencyConflictError(
            f"Idempotency key '{idempotency_key}' was already used with a different request payload"
        )

    return operation, inserted_id is not None


async def claim_pending_operation(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    operation_id: UUID,
) -> TmsOperation | None:
    """Atomically transition PENDING -> IN_PROGRESS so only one caller executes TMS."""
    now = datetime.now(timezone.utc)
    stmt = (
        update(TmsOperation)
        .where(
            TmsOperation.id == operation_id,
            TmsOperation.tms_key_hash == tms_key_hash,
            TmsOperation.status == OperationStatus.PENDING.value,
        )
        .values(
            status=OperationStatus.IN_PROGRESS.value,
            started_at=now,
            attempt_count=TmsOperation.attempt_count + 1,
            updated_at=now,
        )
        .returning(TmsOperation)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def claim_for_reconciliation(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    operation_id: UUID,
    stale_in_progress_seconds: int = MIN_STALE_IN_PROGRESS_SECONDS,
) -> TmsOperation:
    """Lock and transition an uncertain or stale-crashed operation into RECONCILING."""
    if stale_in_progress_seconds < MIN_STALE_IN_PROGRESS_SECONDS:
        raise ValueError(
            f"stale_in_progress_seconds must be >= {MIN_STALE_IN_PROGRESS_SECONDS}"
        )

    stmt = (
        select(TmsOperation)
        .where(
            TmsOperation.id == operation_id,
            TmsOperation.tms_key_hash == tms_key_hash,
        )
        .with_for_update()
    )
    op = (await session.execute(stmt)).scalar_one_or_none()
    if op is None:
        raise RecoveryResourceNotFoundError("TMS operation not found")

    current = OperationStatus(op.status)
    now = datetime.now(timezone.utc)

    if current == OperationStatus.IN_PROGRESS:
        started = op.started_at or op.created_at
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        cutoff = now - timedelta(seconds=stale_in_progress_seconds)
        if started <= cutoff:
            # Guarded two-step transition: IN_PROGRESS -> UNKNOWN -> RECONCILING
            assert_valid_transition(
                current, OperationStatus.UNKNOWN_PENDING_RECONCILIATION
            )
            current = OperationStatus.UNKNOWN_PENDING_RECONCILIATION
            op.status = current.value

    assert_valid_transition(current, OperationStatus.RECONCILING)
    op.status = OperationStatus.RECONCILING.value
    op.updated_at = now
    return op


async def transition_reconciling_to_in_progress(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    operation_id: UUID,
) -> TmsOperation:
    """Move a reconciled-absent operation from RECONCILING -> IN_PROGRESS for safe replay."""
    stmt = (
        select(TmsOperation)
        .where(
            TmsOperation.id == operation_id,
            TmsOperation.tms_key_hash == tms_key_hash,
        )
        .with_for_update()
    )
    op = (await session.execute(stmt)).scalar_one_or_none()
    if op is None:
        raise RecoveryResourceNotFoundError("TMS operation not found")

    current = OperationStatus(op.status)
    assert_valid_transition(current, OperationStatus.IN_PROGRESS)
    now = datetime.now(timezone.utc)
    op.status = OperationStatus.IN_PROGRESS.value
    op.started_at = now
    op.attempt_count = op.attempt_count + 1
    op.updated_at = now
    return op


async def finalize_operation(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    operation_id: UUID,
    target_status: OperationStatus,
    tms_attempts_increment: int = 0,
    mutation_response: ShipmentMutationResponse | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
    reconciliation_outcome: str | None = None,
    mark_reconciled: bool = False,
) -> TmsOperation:
    """Persist final outcome and sync Shipment/NdrCase/OptOut ONLY on SUCCEEDED."""
    stmt = (
        select(TmsOperation)
        .where(
            TmsOperation.id == operation_id,
            TmsOperation.tms_key_hash == tms_key_hash,
        )
        .with_for_update()
    )
    op = (await session.execute(stmt)).scalar_one()
    current = OperationStatus(op.status)
    assert_valid_transition(current, target_status)

    now = datetime.now(timezone.utc)
    op.status = target_status.value
    if tms_attempts_increment > 0:
        op.attempt_count = max(op.attempt_count, tms_attempts_increment)
    if mutation_response is not None:
        op.response_payload = sanitize_response_payload(mutation_response)
    op.last_error_code = error_code
    op.last_error_message = (
        redact_sensitive_text(error_message) if error_message else None
    )
    op.updated_at = now

    if mark_reconciled:
        op.reconciled_at = now
        op.reconciliation_outcome = reconciliation_outcome

    if target_status in (OperationStatus.SUCCEEDED, OperationStatus.FAILED, OperationStatus.CANCELLED):
        op.completed_at = now

    if target_status == OperationStatus.SUCCEEDED and mutation_response is not None:
        await _apply_confirmed_mutation_to_local_records(
            session, op=op, mutation=mutation_response, now=now
        )

    return op


_NDR_STATUS_BY_OPERATION: dict[str, str] = {
    "reattempt": "reattempt_scheduled",
    "payment_mode": "prepaid_pending",
    "rto": "rto_confirmed",
    "opt_out": "opted_out",
}
_TERMINAL_NDR_STATUSES: tuple[str, ...] = ("closed", "rto_confirmed", "opted_out")


async def _resolve_target_ndr_case_id(
    session: AsyncSession,
    *,
    op: TmsOperation,
    shipment_id: UUID,
) -> UUID | None:
    """Resolve the tenant-scoped active NDR case ID when omitted from the request."""
    if op.ndr_case_id is not None:
        return op.ndr_case_id

    stmt = (
        select(NdrCase.id)
        .where(
            NdrCase.tms_key_hash == op.tms_key_hash,
            NdrCase.shipment_id == shipment_id,
            NdrCase.ndr_status.notin_(_TERMINAL_NDR_STATUSES),
        )
        .order_by(
            case((NdrCase.ndr_status == "open", 0), else_=1),
            NdrCase.attempted_at.desc(),
            NdrCase.attempt_no.desc(),
            NdrCase.created_at.desc(),
            NdrCase.id.desc(),
        )
        .limit(1)
        .with_for_update()
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def _apply_confirmed_mutation_to_local_records(
    session: AsyncSession,
    *,
    op: TmsOperation,
    mutation: ShipmentMutationResponse,
    now: datetime,
) -> None:
    """Update local Shipment, NdrCase, and CustomerOptOut ONLY after TMS confirms."""
    ship_stmt = (
        select(Shipment)
        .where(
            Shipment.id == op.shipment_id,
            Shipment.tms_key_hash == op.tms_key_hash,
        )
        .with_for_update()
    )
    shipment = (await session.execute(ship_stmt)).scalar_one()
    shipment.delivery_status = mutation.status
    shipment.payment_mode = mutation.payment_mode
    shipment.payment_link = validate_payment_link(mutation.payment_link)
    shipment.opted_out = mutation.opted_out
    shipment.address_city = mutation.address.city
    shipment.address_pincode = mutation.address.pincode
    shipment.address_landmark = mutation.address.landmark
    shipment.next_attempt_date = (
        mutation.next_attempt.date if mutation.next_attempt else None
    )
    shipment.next_attempt_slot = (
        mutation.next_attempt.slot if mutation.next_attempt else None
    )
    shipment.last_synced_at = now
    shipment.updated_at = now

    if op.operation_type == "opt_out" or mutation.opted_out:
        opt_stmt = (
            pg_insert(CustomerOptOut)
            .values(
                tms_key_hash=op.tms_key_hash,
                customer_phone_hash=shipment.customer_phone_hash,
                awb=shipment.awb,
                tms_operation_id=op.id,
                opted_out_at=now,
            )
            .on_conflict_do_nothing(constraint="uq_opt_outs_tenant_phone")
        )
        await session.execute(opt_stmt)

    new_ndr_status = _NDR_STATUS_BY_OPERATION.get(op.operation_type)
    if new_ndr_status is not None:
        target_ndr_case_id = await _resolve_target_ndr_case_id(
            session, op=op, shipment_id=shipment.id
        )
        if target_ndr_case_id is not None:
            await session.execute(
                update(NdrCase)
                .where(
                    NdrCase.id == target_ndr_case_id,
                    NdrCase.tms_key_hash == op.tms_key_hash,
                    NdrCase.shipment_id == shipment.id,
                )
                .values(ndr_status=new_ndr_status, updated_at=now)
            )


async def list_operations(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    awb: str | None = None,
    status: str | None = None,
    operation_type: str | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[list[TmsOperation], int]:
    """List tenant-isolated TMS operations with filtering and pagination."""
    conditions = [TmsOperation.tms_key_hash == tms_key_hash]
    if awb:
        conditions.append(TmsOperation.awb == awb)
    if status:
        conditions.append(TmsOperation.status == status)
    if operation_type:
        conditions.append(TmsOperation.operation_type == operation_type)

    total = int(
        (
            await session.execute(
                select(func.count()).select_from(TmsOperation).where(*conditions)
            )
        ).scalar_one()
    )
    offset = (page - 1) * per_page
    rows = list(
        (
            await session.execute(
                select(TmsOperation)
                .where(*conditions)
                .order_by(TmsOperation.created_at.desc(), TmsOperation.id.asc())
                .offset(offset)
                .limit(per_page)
            )
        )
        .scalars()
        .all()
    )
    return rows, total


async def get_operation_by_id(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    operation_id: UUID,
) -> TmsOperation | None:
    """Fetch a single operation strictly scoped by tenant tms_key_hash."""
    stmt = select(TmsOperation).where(
        TmsOperation.id == operation_id,
        TmsOperation.tms_key_hash == tms_key_hash,
    )
    return (await session.execute(stmt)).scalar_one_or_none()
