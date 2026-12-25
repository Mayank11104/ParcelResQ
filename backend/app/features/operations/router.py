"""FastAPI routes for Operations & Overview Dashboard read-only summaries."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.features.operations.schemas import DashboardSummaryResponse
from app.features.operations.service import OperationsDashboardService
from app.shared.dependencies import TenantContext, get_tenant_context

router = APIRouter(prefix="/api/dashboard", tags=["Dashboard"])


def get_operations_dashboard_service() -> OperationsDashboardService:
    """Dependency provider returning the stateless dashboard summary service."""
    return OperationsDashboardService()


@router.get("/summary", response_model=DashboardSummaryResponse)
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
