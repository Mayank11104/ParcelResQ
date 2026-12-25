"""FastAPI endpoints for deterministic, durable Recovery Management."""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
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
from app.features.recovery.state_machine import InvalidOperationTransitionError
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
