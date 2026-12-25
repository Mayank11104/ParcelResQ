"""Strict response schemas for Operations & Overview Dashboard endpoints."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class NdrSummaryMetrics(BaseModel):
    """Aggregate NDR counts partitioned cleanly into open, active recovery, and terminal."""

    model_config = ConfigDict(extra="forbid")

    total_cases: int = Field(ge=0)
    open_cases: int = Field(ge=0)
    active_recovery_cases: int = Field(ge=0)
    terminal_cases: int = Field(ge=0)


class NdrStatusCountItem(BaseModel):
    """Count of NDR cases for a specific ndr_status value."""

    model_config = ConfigDict(extra="forbid")

    ndr_status: str
    count: int = Field(ge=0)


class NdrReasonCountItem(BaseModel):
    """Count of NDR cases grouped by actual database reason_code."""

    model_config = ConfigDict(extra="forbid")

    reason_code: str
    count: int = Field(ge=0)


class RecoverySummaryMetrics(BaseModel):
    """Aggregate TMS operation counts strictly isolating confirmed, failed, and ambiguous states."""

    model_config = ConfigDict(extra="forbid")

    total_operations: int = Field(ge=0)
    succeeded_operations: int = Field(ge=0)
    failed_operations: int = Field(ge=0)
    unknown_pending_reconciliation_operations: int = Field(ge=0)
    in_progress_operations: int = Field(ge=0)
    pending_operations: int = Field(ge=0)
    reconciling_operations: int = Field(ge=0)
    cancelled_operations: int = Field(ge=0)


class OperationStatusCountItem(BaseModel):
    """Count of recovery operations for a specific OperationStatus."""

    model_config = ConfigDict(extra="forbid")

    status: str
    count: int = Field(ge=0)


class OperationTypeBreakdownItem(BaseModel):
    """Recovery operation distribution by operation_type and explicit outcome status."""

    model_config = ConfigDict(extra="forbid")

    operation_type: str
    total: int = Field(ge=0)
    succeeded: int = Field(ge=0)
    failed: int = Field(ge=0)
    unknown_pending_reconciliation: int = Field(ge=0)
    in_progress: int = Field(ge=0)
    pending: int = Field(ge=0)
    reconciling: int = Field(ge=0)
    cancelled: int = Field(ge=0)


class RecentNdrActivityItem(BaseModel):
    """Recent non-PII NDR activity row for the operational dashboard."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    ndr_id: str
    awb: str
    reason_code: str
    ndr_status: str
    preferred_language: str | None
    attempt_no: int
    attempted_at: datetime
    updated_at: datetime


class RecentOperationActivityItem(BaseModel):
    """Recent durable TMS operation activity row without payload secrets."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    awb: str
    operation_type: str
    status: str
    attempt_count: int
    reconciliation_outcome: str | None
    updated_at: datetime
    created_at: datetime


class DashboardSummaryResponse(BaseModel):
    """Combined tenant-scoped operational summary returned by GET /api/dashboard/summary."""

    model_config = ConfigDict(extra="forbid")

    generated_at: datetime
    ndr_summary: NdrSummaryMetrics
    ndr_by_status: list[NdrStatusCountItem]
    ndr_by_reason: list[NdrReasonCountItem]
    recovery_summary: RecoverySummaryMetrics
    recovery_by_status: list[OperationStatusCountItem]
    recovery_by_type: list[OperationTypeBreakdownItem]
    recent_ndrs: list[RecentNdrActivityItem]
    recent_operations: list[RecentOperationActivityItem]
