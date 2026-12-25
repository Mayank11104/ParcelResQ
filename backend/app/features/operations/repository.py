"""Read-only tenant-scoped SQL aggregation queries for Operations Dashboard metrics."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.ndr.models import NdrCase
from app.features.recovery.models import TmsOperation

TERMINAL_NDR_STATUSES: frozenset[str] = frozenset(
    {"closed", "rto_confirmed", "opted_out"}
)


async def fetch_ndr_counts_by_status(
    session: AsyncSession,
    *,
    tms_key_hash: str,
) -> list[tuple[str, int]]:
    """Return (ndr_status, count) rows scoped to a single tenant."""
    stmt = (
        select(NdrCase.ndr_status, func.count(NdrCase.id))
        .where(NdrCase.tms_key_hash == tms_key_hash)
        .group_by(NdrCase.ndr_status)
        .order_by(func.count(NdrCase.id).desc(), NdrCase.ndr_status.asc())
    )
    rows = (await session.execute(stmt)).all()
    return [(str(status_val), int(count_val)) for status_val, count_val in rows]


async def fetch_ndr_counts_by_reason(
    session: AsyncSession,
    *,
    tms_key_hash: str,
) -> list[tuple[str, int]]:
    """Return (reason_code, count) rows scoped to a single tenant."""
    stmt = (
        select(NdrCase.reason_code, func.count(NdrCase.id))
        .where(NdrCase.tms_key_hash == tms_key_hash)
        .group_by(NdrCase.reason_code)
        .order_by(func.count(NdrCase.id).desc(), NdrCase.reason_code.asc())
    )
    rows = (await session.execute(stmt)).all()
    return [(str(reason_val), int(count_val)) for reason_val, count_val in rows]


async def fetch_operation_counts_by_type_and_status(
    session: AsyncSession,
    *,
    tms_key_hash: str,
) -> list[tuple[str, str, int]]:
    """Return (operation_type, status, count) rows scoped to a single tenant."""
    stmt = (
        select(
            TmsOperation.operation_type,
            TmsOperation.status,
            func.count(TmsOperation.id),
        )
        .where(TmsOperation.tms_key_hash == tms_key_hash)
        .group_by(TmsOperation.operation_type, TmsOperation.status)
    )
    rows = (await session.execute(stmt)).all()
    return [
        (str(op_type), str(status_val), int(count_val))
        for op_type, status_val, count_val in rows
    ]


async def fetch_recent_ndr_cases(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    limit: int = 8,
) -> list[NdrCase]:
    """Return the most recent NDR cases for one tenant ordered by attempt timestamp."""
    stmt = (
        select(NdrCase)
        .where(NdrCase.tms_key_hash == tms_key_hash)
        .order_by(
            NdrCase.attempted_at.desc(),
            NdrCase.updated_at.desc(),
            NdrCase.id.desc(),
        )
        .limit(limit)
    )
    return list((await session.scalars(stmt)).all())


async def fetch_recent_recovery_operations(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    limit: int = 8,
) -> list[TmsOperation]:
    """Return the most recently updated recovery operations for one tenant."""
    stmt = (
        select(TmsOperation)
        .where(TmsOperation.tms_key_hash == tms_key_hash)
        .order_by(
            TmsOperation.updated_at.desc(),
            TmsOperation.created_at.desc(),
            TmsOperation.id.desc(),
        )
        .limit(limit)
    )
    return list((await session.scalars(stmt)).all())
