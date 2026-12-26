"""FastAPI routes for Operations Dashboard, Health Monitor, and Analytics."""

from datetime import datetime, timezone
import time

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db_session
from app.features.automation.models import (
    AutomationControl,
    AutomationJobRun,
    NdrBackfillJob,
    NdrIngestionState,
)
from app.features.automation.recovery_queue import check_automated_contact_allowed
from app.features.conversations.models import Conversation
from app.features.operations.analytics import (
    AnalyticsSummaryResponse,
    compute_analytics_summary,
)
from app.features.operations.schemas import DashboardSummaryResponse
from app.features.operations.service import OperationsDashboardService
from app.features.recovery.models import TmsOperation
from app.integrations.llm import is_india_resident_bedrock_route
from app.shared.dependencies import (
    OpsAuthContext,
    TenantContext,
    get_tenant_context,
    require_ops_auth,
)

router = APIRouter(prefix="/api", tags=["Dashboard & Operations"])


def get_operations_dashboard_service() -> OperationsDashboardService:
    """Dependency provider returning the stateless dashboard summary service."""
    return OperationsDashboardService()


@router.get("/dashboard/summary", response_model=DashboardSummaryResponse)
async def get_dashboard_summary(
    recent_limit: int = Query(default=8, ge=1, le=20),
    tenant: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
    service: OperationsDashboardService = Depends(get_operations_dashboard_service),
) -> DashboardSummaryResponse:
    """Return tenant-scoped NDR and recovery operation counts plus recent activity."""
    return await service.get_dashboard_summary(
        session,
        tenant=tenant,
        recent_limit=recent_limit,
    )


@router.get("/analytics/summary", response_model=AnalyticsSummaryResponse)
async def get_analytics_summary(
    response: Response,
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    reason_code: str | None = Query(default=None, max_length=64),
    recovery_status: str | None = Query(default=None, max_length=32),
    _ops: OpsAuthContext = Depends(require_ops_auth),
    tenant: TenantContext = Depends(get_tenant_context),
    settings: Settings = Depends(get_settings),
    session: AsyncSession = Depends(get_db_session),
) -> AnalyticsSummaryResponse:
    """Return verified persisted analytics metrics scoped strictly to this tenant."""
    response.headers["Cache-Control"] = "no-store"
    return await compute_analytics_summary(
        session,
        tms_key_hash=tenant.tms_key_hash,
        settings=settings,
        date_from=date_from,
        date_to=date_to,
        reason_code=reason_code,
        recovery_status=recovery_status,
    )


@router.get("/operations/health")
async def get_operations_health(
    response: Response,
    _ops: OpsAuthContext = Depends(require_ops_auth),
    tenant: TenantContext = Depends(get_tenant_context),
    settings: Settings = Depends(get_settings),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    """Return honest component health without falsely marking unprobed externals healthy."""
    response.headers["Cache-Control"] = "no-store"
    now = datetime.now(timezone.utc)

    db_status = "error"
    db_latency_ms: float | None = None
    try:
        t0 = time.perf_counter()
        await session.execute(text("SELECT 1"))
        db_latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        db_status = "ok"
    except Exception:
        db_status = "error"

    ingest_row = (
        await session.execute(
            select(NdrIngestionState).where(
                NdrIngestionState.tms_key_hash == tenant.tms_key_hash,
                NdrIngestionState.source_key == "open_poll",
            )
        )
    ).scalar_one_or_none()

    latest_backfill = (
        await session.execute(
            select(NdrBackfillJob)
            .where(NdrBackfillJob.tms_key_hash == tenant.tms_key_hash)
            .order_by(NdrBackfillJob.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    op_counts_rows = (
        await session.execute(
            select(TmsOperation.status, func.count())
            .where(TmsOperation.tms_key_hash == tenant.tms_key_hash)
            .group_by(TmsOperation.status)
        )
    ).all()
    op_counts = {str(status_val): int(cnt) for status_val, cnt in op_counts_rows}

    due_reminders = int(
        (
            await session.execute(
                select(func.count())
                .select_from(Conversation)
                .where(
                    Conversation.tms_key_hash == tenant.tms_key_hash,
                    Conversation.reminder_count == 0,
                    Conversation.reminder_due_at.is_not(None),
                    Conversation.reminder_due_at <= now,
                )
            )
        ).scalar_one()
    )

    last_reminder_run = (
        await session.execute(
            select(AutomationJobRun)
            .where(AutomationJobRun.job_type == "reminder_sweep")
            .order_by(AutomationJobRun.started_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    allowed, block_reason = await check_automated_contact_allowed(
        session, tms_key_hash=tenant.tms_key_hash, settings=settings
    )
    control_rows = list(
        (
            await session.execute(
                select(AutomationControl).where(
                    AutomationControl.scope_key.in_(
                        ("global", f"tenant:{tenant.tms_key_hash}")
                    )
                )
            )
        )
        .scalars()
        .all()
    )
    by_scope = {c.scope_key: c.automated_contact_paused for c in control_rows}

    india_resident = is_india_resident_bedrock_route(
        settings.aws_region, settings.bedrock_model_id
    )
    ai_status = (
        "residency_blocked"
        if settings.bedrock_require_regional_residency and not india_resident
        else "configured_unprobed"
    )

    return {
        "checked_at": now,
        "backend": {"status": "ok"},
        "database": {"status": db_status, "latency_ms": db_latency_ms},
        "tms": {
            "status": "configured_unprobed",
            "note": "External courier API is not live-probed on monitor refresh to protect request quota.",
            "rate_limit_rpm": settings.tms_rate_limit_rpm,
        },
        "ingestion": {
            "poller_enabled": settings.ndr_poller_enabled,
            "interval_seconds": settings.ndr_poller_interval_seconds,
            "last_status": ingest_row.last_status if ingest_row else "idle",
            "last_page_checkpoint": ingest_row.last_page_checkpoint if ingest_row else 1,
            "last_fetched_count": ingest_row.last_fetched_count if ingest_row else 0,
            "last_created_count": ingest_row.last_created_count if ingest_row else 0,
            "last_updated_count": ingest_row.last_updated_count if ingest_row else 0,
            "last_success_at": ingest_row.last_success_at if ingest_row else None,
            "last_error_code": ingest_row.last_error_code if ingest_row else None,
        },
        "dispatcher": {
            "enabled": settings.tms_dispatcher_enabled,
            "interval_seconds": settings.tms_dispatcher_interval_seconds,
            "counts": {
                "PENDING": op_counts.get("PENDING", 0),
                "IN_PROGRESS": op_counts.get("IN_PROGRESS", 0),
                "RECONCILING": op_counts.get("RECONCILING", 0),
                "SUCCEEDED": op_counts.get("SUCCEEDED", 0),
                "FAILED": op_counts.get("FAILED", 0),
                "UNKNOWN_PENDING_RECONCILIATION": op_counts.get(
                    "UNKNOWN_PENDING_RECONCILIATION", 0
                ),
            },
        },
        "reminder_worker": {
            "enabled": settings.reminder_worker_enabled,
            "interval_seconds": settings.reminder_worker_interval_seconds,
            "due_count": due_reminders,
            "last_run_at": last_reminder_run.completed_at if last_reminder_run else None,
            "last_run_status": last_reminder_run.status if last_reminder_run else None,
        },
        "backfill": (
            {
                "id": str(latest_backfill.id),
                "status": latest_backfill.status,
                "current_page": latest_backfill.current_page,
                "last_completed_page": latest_backfill.last_completed_page,
                "records_discovered": latest_backfill.records_discovered,
                "records_imported": latest_backfill.records_imported,
                "records_skipped": latest_backfill.records_skipped,
                "records_failed": latest_backfill.records_failed,
                "started_at": latest_backfill.started_at,
                "completed_at": latest_backfill.completed_at,
                "last_error_code": latest_backfill.last_error_code,
            }
            if latest_backfill
            else None
        ),
        "messaging_transport": {
            "status": "persisted_only",
            "note": "No external WhatsApp or SMS transport is connected. Outbound messages stay stored locally as persisted.",
        },
        "ai": {
            "status": ai_status,
            "region": settings.aws_region,
            "residency_guard_enabled": settings.bedrock_require_regional_residency,
            "india_resident_route_verified": india_resident,
            "note": (
                "Automated AI calls are paused because the configured Bedrock route is not in the approved India-geographic inference profile allowlist. Safe rule-based fallback remains active."
                if ai_status == "residency_blocked"
                else "India-geographic profile allowlist check passed (cross-region routing is not single-region residency); external Bedrock connectivity is not probed on monitor load."
            ),
        },
        "controls": {
            "automated_contact_enabled_config": settings.automated_contact_enabled,
            "automated_contact_allowed": allowed,
            "block_reason": block_reason,
            "global_paused": by_scope.get("global"),
            "tenant_paused": by_scope.get(f"tenant:{tenant.tms_key_hash}"),
        },
        "retention": {
            "message_retention_days": settings.message_retention_days,
        },
        "deployment_mode": "single_process",
    }
