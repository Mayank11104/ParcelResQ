"""Read-only dashboard aggregation service for ParcelResQ Operations."""

from collections import defaultdict
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.features.operations.repository import (
    TERMINAL_NDR_STATUSES,
    fetch_ndr_counts_by_reason,
    fetch_ndr_counts_by_status,
    fetch_operation_counts_by_type_and_status,
    fetch_recent_ndr_cases,
    fetch_recent_recovery_operations,
)
from app.features.operations.schemas import (
    DashboardSummaryResponse,
    NdrReasonCountItem,
    NdrStatusCountItem,
    NdrSummaryMetrics,
    OperationStatusCountItem,
    OperationTypeBreakdownItem,
    RecentNdrActivityItem,
    RecentOperationActivityItem,
    RecoverySummaryMetrics,
)
from app.features.recovery.state_machine import OperationStatus
from app.shared.dependencies import TenantContext

ORDERED_OPERATION_STATUSES: tuple[str, ...] = (
    OperationStatus.SUCCEEDED.value,
    OperationStatus.FAILED.value,
    OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value,
    OperationStatus.IN_PROGRESS.value,
    OperationStatus.RECONCILING.value,
    OperationStatus.PENDING.value,
    OperationStatus.CANCELLED.value,
)


class OperationsDashboardService:
    """Assembles tenant-scoped operational dashboard metrics without side effects."""

    async def get_dashboard_summary(
        self,
        session: AsyncSession,
        *,
        tenant: TenantContext,
        recent_limit: int = 8,
    ) -> DashboardSummaryResponse:
        ndr_status_rows = await fetch_ndr_counts_by_status(
            session, tms_key_hash=tenant.tms_key_hash
        )
        ndr_reason_rows = await fetch_ndr_counts_by_reason(
            session, tms_key_hash=tenant.tms_key_hash
        )
        op_type_status_rows = await fetch_operation_counts_by_type_and_status(
            session, tms_key_hash=tenant.tms_key_hash
        )
        recent_ndrs = await fetch_recent_ndr_cases(
            session, tms_key_hash=tenant.tms_key_hash, limit=recent_limit
        )
        recent_ops = await fetch_recent_recovery_operations(
            session, tms_key_hash=tenant.tms_key_hash, limit=recent_limit
        )

        total_cases = 0
        open_cases = 0
        terminal_cases = 0
        active_recovery_cases = 0
        ndr_by_status: list[NdrStatusCountItem] = []
        for ndr_status, count in ndr_status_rows:
            total_cases += count
            if ndr_status == "open":
                open_cases += count
            elif ndr_status in TERMINAL_NDR_STATUSES:
                terminal_cases += count
            else:
                active_recovery_cases += count
            ndr_by_status.append(
                NdrStatusCountItem(ndr_status=ndr_status, count=count)
            )

        status_totals: dict[str, int] = defaultdict(int)
        by_type: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for op_type, op_status, count in op_type_status_rows:
            status_totals[op_status] += count
            by_type[op_type][op_status] += count
            by_type[op_type]["_total"] += count

        total_ops = sum(status_totals.values())
        recovery_summary = RecoverySummaryMetrics(
            total_operations=total_ops,
            succeeded_operations=status_totals[OperationStatus.SUCCEEDED.value],
            failed_operations=status_totals[OperationStatus.FAILED.value],
            unknown_pending_reconciliation_operations=status_totals[
                OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value
            ],
            in_progress_operations=status_totals[OperationStatus.IN_PROGRESS.value],
            pending_operations=status_totals[OperationStatus.PENDING.value],
            reconciling_operations=status_totals[OperationStatus.RECONCILING.value],
            cancelled_operations=status_totals[OperationStatus.CANCELLED.value],
        )

        recovery_by_status: list[OperationStatusCountItem] = [
            OperationStatusCountItem(status=status_name, count=status_totals[status_name])
            for status_name in ORDERED_OPERATION_STATUSES
        ]
        known_status_set = set(ORDERED_OPERATION_STATUSES)
        for extra_status in sorted(k for k in status_totals if k not in known_status_set):
            recovery_by_status.append(
                OperationStatusCountItem(
                    status=extra_status, count=status_totals[extra_status]
                )
            )

        recovery_by_type = [
            OperationTypeBreakdownItem(
                operation_type=op_type,
                total=counts["_total"],
                succeeded=counts[OperationStatus.SUCCEEDED.value],
                failed=counts[OperationStatus.FAILED.value],
                unknown_pending_reconciliation=counts[
                    OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value
                ],
                in_progress=counts[OperationStatus.IN_PROGRESS.value],
                pending=counts[OperationStatus.PENDING.value],
                reconciling=counts[OperationStatus.RECONCILING.value],
                cancelled=counts[OperationStatus.CANCELLED.value],
            )
            for op_type, counts in sorted(
                by_type.items(), key=lambda pair: (-pair[1]["_total"], pair[0])
            )
        ]

        return DashboardSummaryResponse(
            generated_at=datetime.now(timezone.utc),
            ndr_summary=NdrSummaryMetrics(
                total_cases=total_cases,
                open_cases=open_cases,
                active_recovery_cases=active_recovery_cases,
                terminal_cases=terminal_cases,
            ),
            ndr_by_status=ndr_by_status,
            ndr_by_reason=[
                NdrReasonCountItem(reason_code=reason_code, count=count)
                for reason_code, count in ndr_reason_rows
            ],
            recovery_summary=recovery_summary,
            recovery_by_status=recovery_by_status,
            recovery_by_type=recovery_by_type,
            recent_ndrs=[
                RecentNdrActivityItem(
                    id=item.id,
                    ndr_id=item.ndr_id,
                    awb=item.awb,
                    reason_code=item.reason_code,
                    ndr_status=item.ndr_status,
                    preferred_language=item.preferred_language,
                    attempt_no=item.attempt_no,
                    attempted_at=item.attempted_at,
                    updated_at=item.updated_at,
                )
                for item in recent_ndrs
            ],
            recent_operations=[
                RecentOperationActivityItem(
                    id=op.id,
                    awb=op.awb,
                    operation_type=op.operation_type,
                    status=op.status,
                    attempt_count=op.attempt_count,
                    reconciliation_outcome=op.reconciliation_outcome,
                    updated_at=op.updated_at,
                    created_at=op.created_at,
                )
                for op in recent_ops
            ],
        )
