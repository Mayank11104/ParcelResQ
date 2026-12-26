"""FastAPI endpoints for deterministic, durable Recovery Management."""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db_session
from app.features.automation.models import RecoveryActivationDecision
from app.features.conversations.models import Conversation
from app.features.ndr.models import NdrCase, Shipment
from app.features.recovery.models import TmsOperation
from app.features.recovery.repository import (
    IdempotencyConflictError,
    RecoveryResourceNotFoundError,
)
from app.features.recovery.rules import RecoveryRuleError
from app.features.recovery.schemas import (
    ReconcileOperationRequest,
    RecoveryAddressRequest,
    RecoveryOptOutRequest,
    RecoveryPrepaidRequest,
    RecoveryReattemptRequest,
    RecoveryRtoRequest,
    TmsOperationListResponse,
    TmsOperationResponse,
)
from app.features.recovery.service import RecoveryService
from app.features.recovery.state_machine import InvalidOperationTransitionError, OperationStatus
from app.integrations.dellivery_tms import DelliveryTMSError, DelliveryTMSClient
from app.shared.dependencies import TenantContext, get_tenant_context, get_tms_client
from app.shared.security import redact_sensitive_text

router = APIRouter(prefix="/api/recovery", tags=["Recovery Management"])


def get_recovery_service() -> RecoveryService:
    """Dependency hook allowing deterministic clock/config injection in tests."""
    return RecoveryService()


def _resolve_idempotency_header(
    header_key: str | None, body_key: str | None
) -> str | None:
    h = header_key.strip() if header_key else None
    b = body_key.strip() if body_key else None
    if h and b and h != b:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key header disagrees with request body idempotency_key",
        )
    return h or b


def _raise_http_for_recovery_error(exc: Exception) -> None:
    if isinstance(exc, RecoveryResourceNotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, IdempotencyConflictError):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, RecoveryRuleError):
        raise HTTPException(
            status_code=exc.status_code,
            detail={"error_code": exc.error_code, "message": exc.message},
        )
    if isinstance(exc, InvalidOperationTransitionError):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, DelliveryTMSError):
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
        )
    raise exc


@router.post("/reattempt", response_model=TmsOperationResponse)
async def schedule_reattempt(
    request: RecoveryReattemptRequest,
    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
    tenant: TenantContext = Depends(get_tenant_context),
    tms_client: DelliveryTMSClient = Depends(get_tms_client),
    session: AsyncSession = Depends(get_db_session),
    service: RecoveryService = Depends(get_recovery_service),
) -> TmsOperationResponse:
    effective_key = _resolve_idempotency_header(
        idempotency_key_header, request.idempotency_key
    )
    payload = request.model_copy(update={"idempotency_key": effective_key})
    try:
        return await service.execute_reattempt(
            session, tenant=tenant, tms_client=tms_client, request=payload
        )
    except Exception as exc:
        _raise_http_for_recovery_error(exc)


@router.post("/address", response_model=TmsOperationResponse)
async def update_delivery_address(
    request: RecoveryAddressRequest,
    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
    tenant: TenantContext = Depends(get_tenant_context),
    tms_client: DelliveryTMSClient = Depends(get_tms_client),
    session: AsyncSession = Depends(get_db_session),
    service: RecoveryService = Depends(get_recovery_service),
) -> TmsOperationResponse:
    effective_key = _resolve_idempotency_header(
        idempotency_key_header, request.idempotency_key
    )
    payload = request.model_copy(update={"idempotency_key": effective_key})
    try:
        return await service.execute_address_update(
            session, tenant=tenant, tms_client=tms_client, request=payload
        )
    except Exception as exc:
        _raise_http_for_recovery_error(exc)


@router.post("/prepaid", response_model=TmsOperationResponse)
async def convert_cod_to_prepaid(
    request: RecoveryPrepaidRequest,
    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
    tenant: TenantContext = Depends(get_tenant_context),
    tms_client: DelliveryTMSClient = Depends(get_tms_client),
    session: AsyncSession = Depends(get_db_session),
    service: RecoveryService = Depends(get_recovery_service),
) -> TmsOperationResponse:
    effective_key = _resolve_idempotency_header(
        idempotency_key_header, request.idempotency_key
    )
    payload = request.model_copy(update={"idempotency_key": effective_key})
    try:
        return await service.execute_prepaid(
            session, tenant=tenant, tms_client=tms_client, request=payload
        )
    except Exception as exc:
        _raise_http_for_recovery_error(exc)


@router.post("/rto", response_model=TmsOperationResponse)
async def confirm_rto(
    request: RecoveryRtoRequest,
    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
    tenant: TenantContext = Depends(get_tenant_context),
    tms_client: DelliveryTMSClient = Depends(get_tms_client),
    session: AsyncSession = Depends(get_db_session),
    service: RecoveryService = Depends(get_recovery_service),
) -> TmsOperationResponse:
    effective_key = _resolve_idempotency_header(
        idempotency_key_header, request.idempotency_key
    )
    payload = request.model_copy(update={"idempotency_key": effective_key})
    try:
        return await service.execute_rto(
            session, tenant=tenant, tms_client=tms_client, request=payload
        )
    except Exception as exc:
        _raise_http_for_recovery_error(exc)


@router.post("/opt-out", response_model=TmsOperationResponse)
async def opt_out_customer(
    request: RecoveryOptOutRequest,
    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
    tenant: TenantContext = Depends(get_tenant_context),
    tms_client: DelliveryTMSClient = Depends(get_tms_client),
    session: AsyncSession = Depends(get_db_session),
    service: RecoveryService = Depends(get_recovery_service),
) -> TmsOperationResponse:
    effective_key = _resolve_idempotency_header(
        idempotency_key_header, request.idempotency_key
    )
    payload = request.model_copy(update={"idempotency_key": effective_key})
    try:
        return await service.execute_opt_out(
            session, tenant=tenant, tms_client=tms_client, request=payload
        )
    except Exception as exc:
        _raise_http_for_recovery_error(exc)


@router.get("/operations", response_model=TmsOperationListResponse)
async def list_recovery_operations(
    awb: str | None = Query(default=None),
    op_status: str | None = Query(default=None, alias="status"),
    operation_type: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    tenant: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
    service: RecoveryService = Depends(get_recovery_service),
) -> TmsOperationListResponse:
    return await service.get_operations(
        session,
        tenant=tenant,
        awb=awb,
        status=op_status,
        operation_type=operation_type,
        page=page,
        per_page=per_page,
    )


@router.get("/summary")
async def get_recovery_summary(
    response: Response,
    tenant: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, int]:
    """Return persisted lifecycle counts for Recovery Management (zero synthetic values)."""
    response.headers["Cache-Control"] = "no-store"
    t = tenant.tms_key_hash

    total_cases = int(
        (await session.execute(select(func.count()).select_from(NdrCase).where(NdrCase.tms_key_hash == t))).scalar_one()
    )
    conv_rows = (
        await session.execute(
            select(Conversation.workflow_stage, Conversation.status, Conversation.human_takeover, func.count())
            .where(Conversation.tms_key_hash == t)
            .group_by(Conversation.workflow_stage, Conversation.status, Conversation.human_takeover)
        )
    ).all()
    awaiting_customer = 0
    customer_accepted = 0
    awaiting_confirmation = 0
    awaiting_operator = 0
    for wf_stage, conv_status, takeover, cnt in conv_rows:
        c = int(cnt)
        if conv_status == "awaiting_customer":
            awaiting_customer += c
        if wf_stage == "awaiting_confirmation":
            awaiting_confirmation += c
            customer_accepted += c
        elif wf_stage in ("executing", "awaiting_reconciliation", "completed_recovery"):
            customer_accepted += c
        if conv_status == "awaiting_operator" or takeover or wf_stage == "escalated":
            awaiting_operator += c

    op_rows = (
        await session.execute(
            select(TmsOperation.status, func.count())
            .where(
                TmsOperation.tms_key_hash == t,
                TmsOperation.operation_type.in_(("reattempt", "address", "payment_mode")),
            )
            .group_by(TmsOperation.status)
        )
    ).all()
    op_map = {str(s): int(c) for s, c in op_rows}

    return {
        "total_cases": total_cases,
        "awaiting_customer": awaiting_customer,
        "customer_accepted": customer_accepted,
        "awaiting_confirmation": awaiting_confirmation,
        "tms_in_progress": op_map.get(OperationStatus.PENDING.value, 0)
        + op_map.get(OperationStatus.IN_PROGRESS.value, 0)
        + op_map.get(OperationStatus.RECONCILING.value, 0),
        "reconciliation_required": op_map.get(
            OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value, 0
        ),
        "awaiting_operator": awaiting_operator,
        "confirmed_recovery": op_map.get(OperationStatus.SUCCEEDED.value, 0),
        "failed_recovery": op_map.get(OperationStatus.FAILED.value, 0),
    }


@router.get("/cases")
async def list_recovery_cases(
    response: Response,
    awb: str | None = Query(default=None, max_length=64),
    stage: str | None = Query(default=None, max_length=40),
    op_status: str | None = Query(default=None, alias="operation_status", max_length=40),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    tenant: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    """Return paginated joined NDR + Conversation + latest TMS Operation recovery cases."""
    response.headers["Cache-Control"] = "no-store"
    t = tenant.tms_key_hash

    stmt = (
        select(NdrCase, Shipment)
        .join(
            Shipment,
            (Shipment.tms_key_hash == NdrCase.tms_key_hash)
            & (Shipment.id == NdrCase.shipment_id),
        )
        .where(NdrCase.tms_key_hash == t)
    )
    if awb and awb.strip():
        stmt = stmt.where(NdrCase.awb == awb.strip())
    if stage and stage.strip():
        s_clean = stage.strip()
        conv_subq = select(Conversation.ndr_case_id).where(
            Conversation.tms_key_hash == t,
            Conversation.ndr_case_id.is_not(None),
            Conversation.workflow_stage == s_clean,
        )
        stmt = stmt.where(NdrCase.id.in_(conv_subq))
    if op_status and op_status.strip():
        op_subq = select(TmsOperation.shipment_id).where(
            TmsOperation.tms_key_hash == t,
            TmsOperation.status == op_status.strip(),
        )
        stmt = stmt.where(NdrCase.shipment_id.in_(op_subq))

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = int((await session.execute(count_stmt)).scalar_one())

    rows = (
        await session.execute(
            stmt.order_by(NdrCase.attempted_at.desc(), NdrCase.id.asc())
            .offset((page - 1) * per_page)
            .limit(per_page)
        )
    ).all()

    case_ids = [c.id for c, _ in rows]
    ship_ids = list({s.id for _, s in rows})

    convs_by_case: dict[UUID, Conversation] = {}
    if case_ids:
        conv_rows = list(
            (
                await session.execute(
                    select(Conversation).where(
                        Conversation.tms_key_hash == t,
                        Conversation.ndr_case_id.in_(case_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        convs_by_case = {c.ndr_case_id: c for c in conv_rows if c.ndr_case_id is not None}

    latest_op_by_ship: dict[UUID, TmsOperation] = {}
    if ship_ids:
        op_rows = list(
            (
                await session.execute(
                    select(TmsOperation)
                    .where(
                        TmsOperation.tms_key_hash == t,
                        TmsOperation.shipment_id.in_(ship_ids),
                    )
                    .order_by(TmsOperation.created_at.desc(), TmsOperation.id.desc())
                )
            )
            .scalars()
            .all()
        )
        for op in op_rows:
            if op.shipment_id not in latest_op_by_ship:
                latest_op_by_ship[op.shipment_id] = op

    latest_dec_by_case: dict[UUID, RecoveryActivationDecision] = {}
    if case_ids:
        dec_rows = list(
            (
                await session.execute(
                    select(RecoveryActivationDecision)
                    .where(
                        RecoveryActivationDecision.tms_key_hash == t,
                        RecoveryActivationDecision.ndr_case_id.in_(case_ids),
                    )
                    .order_by(RecoveryActivationDecision.decided_at.desc())
                )
            )
            .scalars()
            .all()
        )
        for d in dec_rows:
            if d.ndr_case_id not in latest_dec_by_case:
                latest_dec_by_case[d.ndr_case_id] = d

    items: list[dict[str, object]] = []
    for case, ship in rows:
        conv = convs_by_case.get(case.id)
        op = latest_op_by_ship.get(ship.id)
        dec = latest_dec_by_case.get(case.id)
        hist = list((op.audit_metadata or {}).get("reconciliation_history", [])) if op else []
        items.append(
            {
                "ndr_case_id": str(case.id),
                "ndr_id": case.ndr_id,
                "awb": case.awb,
                "brand": ship.brand,
                "reason_code": case.reason_code,
                "ndr_status": case.ndr_status,
                "delivery_status": ship.delivery_status,
                "payment_mode": ship.payment_mode,
                "cod_amount": ship.cod_amount,
                "opted_out": ship.opted_out,
                "attempted_at": case.attempted_at,
                "customer_display_name": ship.customer_display_name,
                "customer_phone_masked": ship.customer_phone_masked,
                "conversation_id": str(conv.id) if conv else None,
                "conversation_status": conv.status if conv else None,
                "workflow_stage": conv.workflow_stage if conv else None,
                "human_takeover": conv.human_takeover if conv else False,
                "handoff_reason": conv.handoff_reason if conv else None,
                "pending_action_type": conv.pending_action_type if conv else None,
                "pending_action_expires_at": conv.pending_action_expires_at if conv else None,
                "latest_decision": dec.decision if dec else None,
                "latest_decision_reason": dec.reason_code if dec else None,
                "latest_operation_id": str(op.id) if op else None,
                "latest_operation_type": op.operation_type if op else None,
                "latest_operation_status": op.status if op else None,
                "latest_operation_attempts": op.attempt_count if op else 0,
                "latest_operation_error_code": op.last_error_code if op else None,
                "latest_operation_updated_at": op.updated_at if op else None,
                "reconciliation_history": hist,
            }
        )

    total_pages = (total + per_page - 1) // per_page if total > 0 else 0
    return {
        "items": items,
        "page": page,
        "per_page": per_page,
        "total": total,
        "total_pages": total_pages,
    }


@router.get("/operations/{operation_id}", response_model=TmsOperationResponse)
async def get_recovery_operation(
    operation_id: UUID,
    tenant: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
    service: RecoveryService = Depends(get_recovery_service),
) -> TmsOperationResponse:
    try:
        return await service.get_operation_detail(
            session, tenant=tenant, operation_id=operation_id
        )
    except Exception as exc:
        _raise_http_for_recovery_error(exc)


@router.post("/operations/{operation_id}/reconcile", response_model=TmsOperationResponse)
async def reconcile_recovery_operation(
    operation_id: UUID,
    body: ReconcileOperationRequest | None = None,
    tenant: TenantContext = Depends(get_tenant_context),
    tms_client: DelliveryTMSClient = Depends(get_tms_client),
    session: AsyncSession = Depends(get_db_session),
    service: RecoveryService = Depends(get_recovery_service),
) -> TmsOperationResponse:
    try:
        return await service.reconcile_operation(
            session,
            tenant=tenant,
            tms_client=tms_client,
            operation_id=operation_id,
            address_override=body,
        )
    except Exception as exc:
        _raise_http_for_recovery_error(exc)
