"""FastAPI endpoints for tenant-isolated NDR Management."""

from datetime import datetime, timedelta, timezone
import math
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db_session
from app.features.conversations.models import Conversation
from app.features.ndr.ingestion import NdrIngestionService
from app.features.ndr.models import NdrCase
from app.features.ndr.repository import get_ndr_case_by_id, list_ndr_cases
from app.features.ndr.schemas import (
    NdrCaseDetailResponse,
    NdrCaseListResponse,
    NdrCaseSummaryResponse,
    NdrPollSyncResponse,
    NdrRecentOperationSummary,
    ShipmentSummaryResponse,
    WebhookIngestResponse,
)
from app.features.recovery.models import CustomerOptOut, TmsOperation
from app.integrations.dellivery_tms import DelliveryTMSError, DelliveryTMSClient
from app.shared.dependencies import (
    TenantContext,
    get_tenant_context,
    get_tms_client,
    get_webhook_tenant_context,
)
from app.shared.rate_limit import SlidingWindowRateLimiter, hash_rate_limit_subject
from app.shared.security import redact_sensitive_text

router = APIRouter(prefix="/api", tags=["NDR Management"])
_ingestion_service = NdrIngestionService()
_WEBHOOK_RATE_LIMITERS: dict[int, SlidingWindowRateLimiter] = {}


def _get_webhook_limiter(rpm: int) -> SlidingWindowRateLimiter:
    limiter = _WEBHOOK_RATE_LIMITERS.get(rpm)
    if limiter is None:
        limiter = SlidingWindowRateLimiter(max_requests=rpm, window_seconds=60.0)
        _WEBHOOK_RATE_LIMITERS[rpm] = limiter
    return limiter


def reset_webhook_rate_limiters() -> None:
    """Clear webhook throttling state (intended strictly for isolated tests)."""
    for limiter in _WEBHOOK_RATE_LIMITERS.values():
        limiter.reset()


def _evaluate_display_eligibility(
    case: NdrCase,
    *,
    global_opt_out: bool,
    max_ndr_age_hours: int,
) -> tuple[str, str]:
    ship = case.shipment
    if ship.opted_out or global_opt_out:
        return "ineligible", "Customer opted out of automated contact."
    if ship.delivery_status == "RTO_CONFIRMED":
        return "ineligible", "Return to sender is already confirmed."
    if ship.delivery_status != "NDR":
        return "ineligible", f"Shipment is no longer awaiting NDR action ({ship.delivery_status})."
    if case.ndr_status != "open":
        return "ineligible", f"Issue status is {case.ndr_status}."
    att = case.attempted_at
    if att.tzinfo is None:
        att = att.replace(tzinfo=timezone.utc)
    if (datetime.now(timezone.utc) - att) > timedelta(hours=max_ndr_age_hours):
        return "ineligible", f"Issue exceeds the {max_ndr_age_hours}-hour outreach age window."
    return "eligible", "Open and within eligibility rules (re-verified live before activation)."


def _to_summary(
    case: NdrCase,
    *,
    eligibility_status: str | None = None,
    eligibility_reason: str | None = None,
    recovery_status: str | None = None,
    conversation_id: UUID | None = None,
) -> NdrCaseSummaryResponse:
    ship = case.shipment
    return NdrCaseSummaryResponse(
        id=case.id,
        ndr_id=case.ndr_id,
        awb=case.awb,
        brand=ship.brand,
        reason_code=case.reason_code,
        courier_remark=case.courier_remark,
        attempt_no=case.attempt_no,
        attempted_at=case.attempted_at,
        preferred_language=case.preferred_language,
        ndr_status=case.ndr_status,
        delivery_status=ship.delivery_status,
        payment_mode=ship.payment_mode,
        cod_amount=ship.cod_amount,
        address_city=ship.address_city,
        address_pincode=ship.address_pincode,
        ingestion_source=case.ingestion_source,
        opted_out=ship.opted_out,
        customer_display_name=ship.customer_display_name,
        customer_phone_masked=ship.customer_phone_masked,
        items_summary=list(ship.items_summary or []),
        eligibility_status=eligibility_status,
        eligibility_reason=eligibility_reason,
        recovery_status=recovery_status,
        conversation_id=conversation_id,
        created_at=case.created_at,
        updated_at=case.updated_at,
    )


@router.get("/ndr", response_model=NdrCaseListResponse)
async def list_ndrs(
    ndr_status: str | None = Query(default=None, alias="status"),
    reason_code: str | None = Query(default=None),
    language: str | None = Query(default=None),
    awb: str | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    eligibility: str | None = Query(default=None),
    recovery_status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    tenant: TenantContext = Depends(get_tenant_context),
    settings: Settings = Depends(get_settings),
    session: AsyncSession = Depends(get_db_session),
) -> NdrCaseListResponse:
    """List tenant-scoped NDR cases with server-side filtering and pagination."""
    rows, total = await list_ndr_cases(
        session,
        tms_key_hash=tenant.tms_key_hash,
        status=ndr_status,
        reason_code=reason_code,
        language=language,
        awb=awb,
        date_from=date_from,
        date_to=date_to,
        eligibility=eligibility,
        recovery_status=recovery_status,
        max_ndr_age_hours=settings.max_ndr_age_hours,
        page=page,
        per_page=per_page,
    )

    opt_hashes: set[str] = set()
    conv_by_case: dict[UUID, UUID] = {}
    op_status_by_ship: dict[UUID, str] = {}
    if rows:
        phone_hashes = list({r.shipment.customer_phone_hash for r in rows})
        case_ids = [r.id for r in rows]
        ship_ids = list({r.shipment_id for r in rows})
        opt_hashes = set(
            (
                await session.execute(
                    select(CustomerOptOut.customer_phone_hash).where(
                        CustomerOptOut.tms_key_hash == tenant.tms_key_hash,
                        CustomerOptOut.customer_phone_hash.in_(phone_hashes),
                    )
                )
            )
            .scalars()
            .all()
        )
        for conv_id, ndr_cid in (
            await session.execute(
                select(Conversation.id, Conversation.ndr_case_id).where(
                    Conversation.tms_key_hash == tenant.tms_key_hash,
                    Conversation.ndr_case_id.in_(case_ids),
                )
            )
        ).all():
            if ndr_cid is not None:
                conv_by_case[ndr_cid] = conv_id
        for ship_id, st in (
            await session.execute(
                select(TmsOperation.shipment_id, TmsOperation.status)
                .where(
                    TmsOperation.tms_key_hash == tenant.tms_key_hash,
                    TmsOperation.shipment_id.in_(ship_ids),
                )
                .order_by(TmsOperation.created_at.desc())
            )
        ).all():
            if ship_id not in op_status_by_ship:
                op_status_by_ship[ship_id] = str(st)

    total_pages = math.ceil(total / per_page) if total > 0 else 0
    items: list[NdrCaseSummaryResponse] = []
    for row in rows:
        elig_st, elig_rsn = _evaluate_display_eligibility(
            row,
            global_opt_out=row.shipment.customer_phone_hash in opt_hashes,
            max_ndr_age_hours=settings.max_ndr_age_hours,
        )
        items.append(
            _to_summary(
                row,
                eligibility_status=elig_st,
                eligibility_reason=elig_rsn,
                recovery_status=op_status_by_ship.get(row.shipment_id, "not_started"),
                conversation_id=conv_by_case.get(row.id),
            )
        )
    return NdrCaseListResponse(
        items=items,
        page=page,
        per_page=per_page,
        total=total,
        total_pages=total_pages,
    )


@router.get("/ndr/{case_id}", response_model=NdrCaseDetailResponse)
async def get_ndr_detail(
    case_id: UUID,
    tenant: TenantContext = Depends(get_tenant_context),
    settings: Settings = Depends(get_settings),
    session: AsyncSession = Depends(get_db_session),
) -> NdrCaseDetailResponse:
    """Retrieve a single tenant-scoped NDR case and minimized shipment metadata."""
    case = await get_ndr_case_by_id(
        session,
        tms_key_hash=tenant.tms_key_hash,
        case_id=case_id,
    )
    if case is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="NDR case not found",
        )
    global_opt = (
        await session.execute(
            select(CustomerOptOut.id).where(
                CustomerOptOut.tms_key_hash == tenant.tms_key_hash,
                CustomerOptOut.customer_phone_hash == case.shipment.customer_phone_hash,
            )
        )
    ).scalar_one_or_none() is not None
    conv_id = (
        await session.execute(
            select(Conversation.id).where(
                Conversation.tms_key_hash == tenant.tms_key_hash,
                Conversation.ndr_case_id == case.id,
            )
        )
    ).scalar_one_or_none()
    recent_ops = list(
        (
            await session.execute(
                select(TmsOperation)
                .where(
                    TmsOperation.tms_key_hash == tenant.tms_key_hash,
                    TmsOperation.shipment_id == case.shipment_id,
                )
                .order_by(TmsOperation.created_at.desc())
                .limit(10)
            )
        )
        .scalars()
        .all()
    )
    elig_st, elig_rsn = _evaluate_display_eligibility(
        case,
        global_opt_out=global_opt,
        max_ndr_age_hours=settings.max_ndr_age_hours,
    )
    summary = _to_summary(
        case,
        eligibility_status=elig_st,
        eligibility_reason=elig_rsn,
        recovery_status=recent_ops[0].status if recent_ops else "not_started",
        conversation_id=conv_id,
    )
    return NdrCaseDetailResponse(
        **summary.model_dump(),
        shipment=ShipmentSummaryResponse.model_validate(case.shipment),
        recent_operations=[
            NdrRecentOperationSummary(
                id=op.id,
                operation_type=op.operation_type,
                status=op.status,
                attempt_count=op.attempt_count,
                last_error_code=op.last_error_code,
                reconciliation_outcome=op.reconciliation_outcome,
                updated_at=op.updated_at,
            )
            for op in recent_ops
        ],
    )


@router.post("/ndr/poll", response_model=NdrPollSyncResponse)
async def poll_ndrs_from_tms(
    ndr_status: str = Query(default="open", alias="status"),
    per_page: int = Query(default=50, ge=1, le=50),
    tenant: TenantContext = Depends(get_tenant_context),
    tms_client: DelliveryTMSClient = Depends(get_tms_client),
    session: AsyncSession = Depends(get_db_session),
) -> NdrPollSyncResponse:
    """Trigger paginated polling from Dellivery TMS into the tenant's NDR store."""
    try:
        return await _ingestion_service.poll_open_ndrs(
            session,
            tenant=tenant,
            tms_client=tms_client,
            status=ndr_status,
            per_page=per_page,
        )
    except DelliveryTMSError as exc:
        upstream_status = (
            status.HTTP_502_BAD_GATEWAY
            if exc.status_code is None
            or exc.status_code in (401, 403)
            or exc.status_code >= 500
            else exc.status_code
        )
        raise HTTPException(
            status_code=upstream_status,
            detail=redact_sensitive_text(exc.message),
        ) from exc


@router.post("/webhooks/tms", response_model=WebhookIngestResponse)
async def receive_tms_webhook(
    request: Request,
    payload: Any = Body(...),
    tenant: TenantContext = Depends(get_webhook_tenant_context),
    tms_client: DelliveryTMSClient = Depends(get_tms_client),
    settings: Settings = Depends(get_settings),
    session: AsyncSession = Depends(get_db_session),
) -> WebhookIngestResponse:
    """Accept authenticated TMS webhook events and hydrate strictly via TMS GET APIs."""
    ip_raw = request.client.host if request.client and request.client.host else "unknown"
    ip_hash = hash_rate_limit_subject(ip_raw)
    limiter = _get_webhook_limiter(settings.webhook_rate_limit_rpm)
    allowed, retry_after = limiter.check_and_record(
        f"wh:{tenant.tms_key_hash[:12]}:{ip_hash}"
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Webhook rate limit exceeded",
            headers={"Retry-After": str(retry_after)},
        )
    try:
        return await _ingestion_service.ingest_webhook(
            session,
            tenant=tenant,
            tms_client=tms_client,
            payload=payload,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=redact_sensitive_text(str(exc)),
        ) from exc
    except DelliveryTMSError as exc:
        upstream_status = (
            status.HTTP_502_BAD_GATEWAY
            if exc.status_code is None
            or exc.status_code in (401, 403)
            or exc.status_code >= 500
            else exc.status_code
        )
        raise HTTPException(
            status_code=upstream_status,
            detail=redact_sensitive_text(exc.message),
        ) from exc
