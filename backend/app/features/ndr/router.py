"""FastAPI endpoints for tenant-isolated NDR Management."""

import math
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.features.ndr.ingestion import NdrIngestionService
from app.features.ndr.models import NdrCase
from app.features.ndr.repository import get_ndr_case_by_id, list_ndr_cases
from app.features.ndr.schemas import (
    NdrCaseDetailResponse,
    NdrCaseListResponse,
    NdrCaseSummaryResponse,
    NdrPollSyncResponse,
    ShipmentSummaryResponse,
    WebhookIngestResponse,
)
from app.integrations.dellivery_tms import DelliveryTMSError, DelliveryTMSClient
from app.shared.dependencies import (
    TenantContext,
    get_tenant_context,
    get_tms_client,
    get_webhook_tenant_context,
)
from app.shared.security import redact_sensitive_text

router = APIRouter(prefix="/api", tags=["NDR Management"])
_ingestion_service = NdrIngestionService()


def _to_summary(case: NdrCase) -> NdrCaseSummaryResponse:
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
        created_at=case.created_at,
        updated_at=case.updated_at,
    )


@router.get("/ndr", response_model=NdrCaseListResponse)
async def list_ndrs(
    ndr_status: str | None = Query(default=None, alias="status"),
    reason_code: str | None = Query(default=None),
    language: str | None = Query(default=None),
    awb: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    tenant: TenantContext = Depends(get_tenant_context),
    session: AsyncSession = Depends(get_db_session),
) -> NdrCaseListResponse:
    """List tenant-scoped NDR cases with filtering and pagination."""
    rows, total = await list_ndr_cases(
        session,
        tms_key_hash=tenant.tms_key_hash,
        status=ndr_status,
        reason_code=reason_code,
        language=language,
        awb=awb,
        page=page,
        per_page=per_page,
    )
    total_pages = math.ceil(total / per_page) if total > 0 else 0
    return NdrCaseListResponse(
        items=[_to_summary(row) for row in rows],
        page=page,
        per_page=per_page,
        total=total,
        total_pages=total_pages,
    )


@router.get("/ndr/{case_id}", response_model=NdrCaseDetailResponse)
async def get_ndr_detail(
    case_id: UUID,
    tenant: TenantContext = Depends(get_tenant_context),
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
    summary = _to_summary(case)
    return NdrCaseDetailResponse(
        **summary.model_dump(),
        shipment=ShipmentSummaryResponse.model_validate(case.shipment),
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
    payload: Any = Body(...),
    tenant: TenantContext = Depends(get_webhook_tenant_context),
    tms_client: DelliveryTMSClient = Depends(get_tms_client),
    session: AsyncSession = Depends(get_db_session),
) -> WebhookIngestResponse:
    """Accept authenticated TMS webhook events and hydrate strictly via TMS GET APIs."""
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
