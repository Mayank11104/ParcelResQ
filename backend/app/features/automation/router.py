"""Ops-authenticated FastAPI endpoints for Phase 6 durable automation controls."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db_session, get_session_factory
from app.features.automation.backfill import (
    BackfillConflictError,
    BackfillNotFoundError,
    BackfillStateError,
    HistoricalNdrBackfillManager,
)
from app.features.automation.maintenance import MessageMaintenanceService
from app.features.automation.models import (
    AutomationControl,
    NdrBackfillJob,
    RecoveryActivationDecision,
)
from app.features.automation.polling import ContinuousNdrPoller
from app.features.automation.recovery_queue import (
    RecoveryActivationService,
    check_automated_contact_allowed,
    set_automated_contact_paused,
)
from app.features.automation.reminders import DurableReminderWorker
from app.features.conversations.models import Conversation
from app.features.recovery.dispatcher import TmsOperationDispatcher
from app.integrations.dellivery_tms import DelliveryTMSClient
from app.shared.dependencies import (
    OpsAuthContext,
    TenantContext,
    get_tenant_context,
    get_tms_client,
    require_ops_auth,
)

router = APIRouter(prefix="/api/automation", tags=["Automation"])


class BackfillStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str = Field(default="open", min_length=1, max_length=32)
    per_page: int = Field(default=50, ge=1, le=50)


class BackfillRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_pages: int = Field(default=5, ge=1, le=50)


class BackfillJobResponse(BaseModel):
    id: UUID
    status_filter: str
    per_page: int
    status: str
    current_page: int
    last_completed_page: int
    records_discovered: int
    records_imported: int
    records_skipped: int
    records_failed: int
    last_error_code: str | None = None
    last_error_message: str | None = None
    started_at: datetime | None = None
    paused_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime


class PollRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_pages: int | None = Field(default=None, ge=1, le=50)


class ActivationRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_items: int = Field(default=20, ge=1, le=100)
    send_initial_message: bool = True


class KillSwitchUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: Literal["global", "tenant"] = "tenant"
    reason: str | None = Field(default=None, max_length=160)


class LegalHoldRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    legal_hold: bool


def _to_backfill_resp(job: NdrBackfillJob) -> BackfillJobResponse:
    return BackfillJobResponse(
        id=job.id,
        status_filter=job.status_filter,
        per_page=job.per_page,
        status=job.status,
        current_page=job.current_page,
        last_completed_page=job.last_completed_page,
        records_discovered=job.records_discovered,
        records_imported=job.records_imported,
        records_skipped=job.records_skipped,
        records_failed=job.records_failed,
        last_error_code=job.last_error_code,
        last_error_message=job.last_error_message,
        started_at=job.started_at,
        paused_at=job.paused_at,
        completed_at=job.completed_at,
        created_at=job.created_at,
    )


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"


@router.post("/backfill", response_model=BackfillJobResponse, status_code=status.HTTP_201_CREATED)
async def start_backfill(
    response: Response,
    payload: BackfillStartRequest,
    _ops: OpsAuthContext = Depends(require_ops_auth),
    tenant: TenantContext = Depends(get_tenant_context),
    tms_client: DelliveryTMSClient = Depends(get_tms_client),
    session: AsyncSession = Depends(get_db_session),
) -> BackfillJobResponse:
    _no_store(response)
    mgr = HistoricalNdrBackfillManager(
        session_factory=get_session_factory(), tms_client=tms_client
    )
    try:
        job = await mgr.start_job(
            session,
            tms_key_hash=tenant.tms_key_hash,
            status_filter=payload.status,
            per_page=payload.per_page,
        )
        return _to_backfill_resp(job)
    except BackfillConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.get("/backfill", response_model=list[BackfillJobResponse])
async def list_backfills(
    response: Response,
    limit: int = Query(default=20, ge=1, le=100),
    _ops: OpsAuthContext = Depends(require_ops_auth),
    tenant: TenantContext = Depends(get_tenant_context),
    tms_client: DelliveryTMSClient = Depends(get_tms_client),
    session: AsyncSession = Depends(get_db_session),
) -> list[BackfillJobResponse]:
    _no_store(response)
    mgr = HistoricalNdrBackfillManager(
        session_factory=get_session_factory(), tms_client=tms_client
    )
    jobs = await mgr.list_jobs(session, tms_key_hash=tenant.tms_key_hash, limit=limit)
    return [_to_backfill_resp(j) for j in jobs]


@router.get("/backfill/{job_id}", response_model=BackfillJobResponse)
async def get_backfill(
    job_id: UUID,
    response: Response,
    _ops: OpsAuthContext = Depends(require_ops_auth),
    tenant: TenantContext = Depends(get_tenant_context),
    tms_client: DelliveryTMSClient = Depends(get_tms_client),
    session: AsyncSession = Depends(get_db_session),
) -> BackfillJobResponse:
    _no_store(response)
    mgr = HistoricalNdrBackfillManager(
        session_factory=get_session_factory(), tms_client=tms_client
    )
    job = await mgr.get_job(session, tms_key_hash=tenant.tms_key_hash, job_id=job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Backfill job not found")
    return _to_backfill_resp(job)


@router.post("/backfill/{job_id}/pause", response_model=BackfillJobResponse)
async def pause_backfill(
    job_id: UUID,
    response: Response,
    _ops: OpsAuthContext = Depends(require_ops_auth),
    tenant: TenantContext = Depends(get_tenant_context),
    tms_client: DelliveryTMSClient = Depends(get_tms_client),
    session: AsyncSession = Depends(get_db_session),
) -> BackfillJobResponse:
    _no_store(response)
    mgr = HistoricalNdrBackfillManager(
        session_factory=get_session_factory(), tms_client=tms_client
    )
    try:
        return _to_backfill_resp(
            await mgr.pause_job(session, tms_key_hash=tenant.tms_key_hash, job_id=job_id)
        )
    except BackfillNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except BackfillStateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/backfill/{job_id}/resume", response_model=BackfillJobResponse)
async def resume_backfill(
    job_id: UUID,
    response: Response,
    _ops: OpsAuthContext = Depends(require_ops_auth),
    tenant: TenantContext = Depends(get_tenant_context),
    tms_client: DelliveryTMSClient = Depends(get_tms_client),
    session: AsyncSession = Depends(get_db_session),
) -> BackfillJobResponse:
    _no_store(response)
    mgr = HistoricalNdrBackfillManager(
        session_factory=get_session_factory(), tms_client=tms_client
    )
    try:
        return _to_backfill_resp(
            await mgr.resume_job(session, tms_key_hash=tenant.tms_key_hash, job_id=job_id)
        )
    except BackfillNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (BackfillStateError, BackfillConflictError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/backfill/{job_id}/run", response_model=BackfillJobResponse)
async def run_backfill_slice(
    job_id: UUID,
    response: Response,
    payload: BackfillRunRequest,
    _ops: OpsAuthContext = Depends(require_ops_auth),
    tenant: TenantContext = Depends(get_tenant_context),
    tms_client: DelliveryTMSClient = Depends(get_tms_client),
) -> BackfillJobResponse:
    _no_store(response)
    mgr = HistoricalNdrBackfillManager(
        session_factory=get_session_factory(), tms_client=tms_client
    )
    try:
        job = await mgr.run_job(tenant=tenant, job_id=job_id, max_pages=payload.max_pages)
        return _to_backfill_resp(job)
    except BackfillNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/poll/run")
async def run_poll_cycle(
    response: Response,
    payload: PollRunRequest,
    _ops: OpsAuthContext = Depends(require_ops_auth),
    tenant: TenantContext = Depends(get_tenant_context),
    tms_client: DelliveryTMSClient = Depends(get_tms_client),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    _no_store(response)
    poller = ContinuousNdrPoller(
        session_factory=get_session_factory(),
        tms_client=tms_client,
        per_page=settings.ndr_poller_per_page,
        max_pages_per_cycle=settings.ndr_poller_max_pages_per_cycle,
    )
    res = await poller.poll_once(tenant=tenant, max_pages=payload.max_pages)
    return {
        "status": res.status,
        "pages_fetched": res.pages_fetched,
        "fetched_count": res.fetched_count,
        "created_count": res.created_count,
        "updated_count": res.updated_count,
        "next_page_checkpoint": res.next_page_checkpoint,
        "error_code": res.error_code,
    }


@router.get("/poll/status")
async def get_poll_status(
    response: Response,
    _ops: OpsAuthContext = Depends(require_ops_auth),
    tenant: TenantContext = Depends(get_tenant_context),
    tms_client: DelliveryTMSClient = Depends(get_tms_client),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    _no_store(response)
    poller = ContinuousNdrPoller(
        session_factory=get_session_factory(), tms_client=tms_client
    )
    st = await poller.get_status(session, tms_key_hash=tenant.tms_key_hash)
    if st is None:
        return {"status": "idle", "last_page_checkpoint": 1}
    return {
        "status": st.last_status,
        "last_page_checkpoint": st.last_page_checkpoint,
        "last_fetched_count": st.last_fetched_count,
        "last_created_count": st.last_created_count,
        "last_updated_count": st.last_updated_count,
        "last_request_count": st.last_request_count,
        "last_success_at": st.last_success_at,
        "last_error_code": st.last_error_code,
    }


@router.post("/recovery/activate")
async def activate_recovery_cases(
    response: Response,
    payload: ActivationRunRequest,
    _ops: OpsAuthContext = Depends(require_ops_auth),
    tenant: TenantContext = Depends(get_tenant_context),
    tms_client: DelliveryTMSClient = Depends(get_tms_client),
    settings: Settings = Depends(get_settings),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    _no_store(response)
    svc = RecoveryActivationService(settings=settings)
    res = await svc.activate_eligible_ndrs(
        session,
        tenant=tenant,
        tms_client=tms_client,
        max_items=payload.max_items,
        source="manual_activation",
        send_initial_message=payload.send_initial_message,
    )
    return {
        "evaluated": res.evaluated,
        "activated": res.activated,
        "skipped": res.skipped,
        "rejected": res.rejected,
        "kill_switch_blocked": res.kill_switch_blocked,
        "reason_counts": res.reason_counts,
    }


@router.get("/recovery/decisions")
async def list_recovery_decisions(
    response: Response,
    limit: int = Query(default=50, ge=1, le=200),
    _ops: OpsAuthContext = Depends(require_ops_auth),
    tenant: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, object]]:
    _no_store(response)
    rows = list(
        (
            await session.execute(
                select(RecoveryActivationDecision)
                .where(RecoveryActivationDecision.tms_key_hash == tenant.tms_key_hash)
                .order_by(RecoveryActivationDecision.decided_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(r.id),
            "ndr_case_id": str(r.ndr_case_id),
            "conversation_id": str(r.conversation_id) if r.conversation_id else None,
            "decision": r.decision,
            "reason_code": r.reason_code,
            "reason_detail": r.reason_detail,
            "source": r.source,
            "ndr_age_hours": r.ndr_age_hours,
            "decided_at": r.decided_at,
        }
        for r in rows
    ]


@router.get("/controls")
async def get_automation_controls(
    response: Response,
    _ops: OpsAuthContext = Depends(require_ops_auth),
    tenant: TenantContext = Depends(get_tenant_context),
    settings: Settings = Depends(get_settings),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    _no_store(response)
    allowed, reason = await check_automated_contact_allowed(
        session, tms_key_hash=tenant.tms_key_hash, settings=settings
    )
    rows = list(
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
    return {
        "automated_contact_allowed": allowed,
        "block_reason": reason,
        "controls": [
            {
                "scope_key": r.scope_key,
                "automated_contact_paused": r.automated_contact_paused,
                "pause_reason": r.pause_reason,
                "updated_at": r.updated_at,
            }
            for r in rows
        ],
    }


@router.post("/controls/pause")
async def pause_automated_contact(
    response: Response,
    payload: KillSwitchUpdateRequest,
    _ops: OpsAuthContext = Depends(require_ops_auth),
    tenant: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    _no_store(response)
    target_hash = None if payload.scope == "global" else tenant.tms_key_hash
    ctrl = await set_automated_contact_paused(
        session,
        paused=True,
        tms_key_hash=target_hash,
        reason=payload.reason or "ops_kill_switch_pause",
        updated_by="ops_api",
    )
    return {
        "scope_key": ctrl.scope_key,
        "automated_contact_paused": ctrl.automated_contact_paused,
        "pause_reason": ctrl.pause_reason,
    }


@router.post("/controls/resume")
async def resume_automated_contact(
    response: Response,
    payload: KillSwitchUpdateRequest,
    _ops: OpsAuthContext = Depends(require_ops_auth),
    tenant: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    _no_store(response)
    target_hash = None if payload.scope == "global" else tenant.tms_key_hash
    ctrl = await set_automated_contact_paused(
        session,
        paused=False,
        tms_key_hash=target_hash,
        reason=payload.reason,
        updated_by="ops_api",
    )
    return {
        "scope_key": ctrl.scope_key,
        "automated_contact_paused": ctrl.automated_contact_paused,
    }


@router.post("/reminders/run")
async def run_reminder_sweep(
    response: Response,
    limit: int = Query(default=25, ge=1, le=100),
    _ops: OpsAuthContext = Depends(require_ops_auth),
    tenant: TenantContext = Depends(get_tenant_context),
    settings: Settings = Depends(get_settings),
) -> dict[str, int]:
    _no_store(response)
    worker = DurableReminderWorker(
        session_factory=get_session_factory(), settings=settings
    )
    res = await worker.run_once(tms_key_hash=tenant.tms_key_hash, limit=limit)
    return {
        "discovered": res.discovered,
        "sent": res.sent,
        "cancelled": res.cancelled,
        "suppressed": res.suppressed,
        "escalated": res.escalated,
        "failed": res.failed,
    }


@router.post("/reconcile/run")
async def run_reconciliation_sweep(
    response: Response,
    limit: int = Query(default=25, ge=1, le=100),
    _ops: OpsAuthContext = Depends(require_ops_auth),
    tenant: TenantContext = Depends(get_tenant_context),
    tms_client: DelliveryTMSClient = Depends(get_tms_client),
) -> dict[str, int]:
    _no_store(response)

    async def _tenant_resolver(key_hash: str) -> TenantContext | None:
        return tenant if key_hash == tenant.tms_key_hash else None

    dispatcher = TmsOperationDispatcher(
        session_factory=get_session_factory(),
        tms_client=tms_client,
        tenant_resolver=_tenant_resolver,
    )
    res = await dispatcher.run_once(limit=limit, tms_key_hash=tenant.tms_key_hash)
    return {
        "discovered": res.discovered,
        "dispatched": res.dispatched,
        "reconciled": res.reconciled,
        "skipped": res.skipped,
        "failed": res.failed,
    }


@router.post("/maintenance/encrypt-legacy")
async def run_legacy_encryption_backfill(
    response: Response,
    batch_size: int = Query(default=100, ge=1, le=500),
    max_batches: int = Query(default=10, ge=1, le=100),
    _ops: OpsAuthContext = Depends(require_ops_auth),
    tenant: TenantContext = Depends(get_tenant_context),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    _no_store(response)
    svc = MessageMaintenanceService(
        session_factory=get_session_factory(), settings=settings
    )
    res = await svc.backfill_encrypt_legacy_messages(
        batch_size=batch_size,
        max_batches=max_batches,
        tms_key_hash=tenant.tms_key_hash,
    )
    return {
        "status": res.status,
        "processed": res.processed,
        "succeeded": res.succeeded,
        "skipped": res.skipped,
        "failed": res.failed,
        "error_code": res.error_code,
    }


@router.post("/maintenance/retention-purge")
async def run_retention_purge(
    response: Response,
    _ops: OpsAuthContext = Depends(require_ops_auth),
    tenant: TenantContext = Depends(get_tenant_context),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    _no_store(response)
    svc = MessageMaintenanceService(
        session_factory=get_session_factory(), settings=settings
    )
    res = await svc.purge_expired_messages(tms_key_hash=tenant.tms_key_hash)
    return {
        "status": res.status,
        "processed": res.processed,
        "purged_messages": res.succeeded,
        "held_conversations_skipped": res.skipped,
        "failed": res.failed,
    }


@router.post("/conversations/{conversation_id}/legal-hold")
async def update_conversation_legal_hold(
    conversation_id: UUID,
    response: Response,
    payload: LegalHoldRequest,
    _ops: OpsAuthContext = Depends(require_ops_auth),
    tenant: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    _no_store(response)
    conv = (
        await session.execute(
            select(Conversation)
            .where(
                Conversation.id == conversation_id,
                Conversation.tms_key_hash == tenant.tms_key_hash,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if conv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found",
        )
    conv.legal_hold = payload.legal_hold
    await session.commit()
    return {"conversation_id": str(conv.id), "legal_hold": conv.legal_hold}
