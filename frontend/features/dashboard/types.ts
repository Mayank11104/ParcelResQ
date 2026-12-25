export type DashboardPanelStatus = "loading" | "unavailable" | "empty" | "ready";

export interface NdrSummaryMetrics {
  total_cases: number;
  open_cases: number;
  active_recovery_cases: number;
  terminal_cases: number;
}

export interface NdrStatusCountItem {
  ndr_status: string;
  count: number;
}

export interface NdrReasonCountItem {
  reason_code: string;
  count: number;
}

export interface RecoverySummaryMetrics {
  total_operations: number;
  succeeded_operations: number;
  failed_operations: number;
  unknown_pending_reconciliation_operations: number;
  in_progress_operations: number;
  pending_operations: number;
  reconciling_operations: number;
  cancelled_operations: number;
}

export interface OperationStatusCountItem {
  status: string;
  count: number;
}

export interface OperationTypeBreakdownItem {
  operation_type: string;
  total: number;
  succeeded: number;
  failed: number;
  unknown_pending_reconciliation: number;
  in_progress: number;
  pending: number;
  reconciling: number;
  cancelled: number;
}

export interface RecentNdrActivityItem {
  id: string;
  ndr_id: string;
  awb: string;
  reason_code: string;
  ndr_status: string;
  preferred_language: string | null;
  attempt_no: number;
  attempted_at: string;
  updated_at: string;
}

export interface RecentOperationActivityItem {
  id: string;
  awb: string;
  operation_type: string;
  status: string;
  attempt_count: number;
  reconciliation_outcome: string | null;
  updated_at: string;
  created_at: string;
}

export interface DashboardSummary {
  generated_at: string;
  ndr_summary: NdrSummaryMetrics;
  ndr_by_status: NdrStatusCountItem[];
  ndr_by_reason: NdrReasonCountItem[];
  recovery_summary: RecoverySummaryMetrics;
  recovery_by_status: OperationStatusCountItem[];
  recovery_by_type: OperationTypeBreakdownItem[];
  recent_ndrs: RecentNdrActivityItem[];
  recent_operations: RecentOperationActivityItem[];
}

export interface BackendHealthStatus {
  ok: boolean;
  status: "ok" | "degraded" | "unavailable";
  backendReachable: boolean;
  checkedAt: string;
  detail: string;
}

export interface ProxyErrorPayload {
  error: string;
  code: string;
  statusCode: number;
  retryAfterSeconds?: number;
}

function isObjectRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isNonNegativeInt(value: unknown): value is number {
  return (
    typeof value === "number" &&
    Number.isInteger(value) &&
    Number.isFinite(value) &&
    value >= 0
  );
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function isNullableString(value: unknown): value is string | null {
  return value === null || typeof value === "string";
}

function isValidNdrStatusItem(value: unknown): value is NdrStatusCountItem {
  return (
    isObjectRecord(value) &&
    isNonEmptyString(value.ndr_status) &&
    isNonNegativeInt(value.count)
  );
}

function isValidNdrReasonItem(value: unknown): value is NdrReasonCountItem {
  return (
    isObjectRecord(value) &&
    isNonEmptyString(value.reason_code) &&
    isNonNegativeInt(value.count)
  );
}

function isValidOperationStatusItem(
  value: unknown,
): value is OperationStatusCountItem {
  return (
    isObjectRecord(value) &&
    isNonEmptyString(value.status) &&
    isNonNegativeInt(value.count)
  );
}

function isValidOperationTypeBreakdownItem(
  value: unknown,
): value is OperationTypeBreakdownItem {
  return (
    isObjectRecord(value) &&
    isNonEmptyString(value.operation_type) &&
    isNonNegativeInt(value.total) &&
    isNonNegativeInt(value.succeeded) &&
    isNonNegativeInt(value.failed) &&
    isNonNegativeInt(value.unknown_pending_reconciliation) &&
    isNonNegativeInt(value.in_progress) &&
    isNonNegativeInt(value.pending) &&
    isNonNegativeInt(value.reconciling) &&
    isNonNegativeInt(value.cancelled)
  );
}

function isValidRecentNdrItem(value: unknown): value is RecentNdrActivityItem {
  return (
    isObjectRecord(value) &&
    isNonEmptyString(value.id) &&
    isNonEmptyString(value.ndr_id) &&
    isNonEmptyString(value.awb) &&
    isNonEmptyString(value.reason_code) &&
    isNonEmptyString(value.ndr_status) &&
    isNullableString(value.preferred_language) &&
    isNonNegativeInt(value.attempt_no) &&
    isNonEmptyString(value.attempted_at) &&
    isNonEmptyString(value.updated_at)
  );
}

function isValidRecentOperationItem(
  value: unknown,
): value is RecentOperationActivityItem {
  return (
    isObjectRecord(value) &&
    isNonEmptyString(value.id) &&
    isNonEmptyString(value.awb) &&
    isNonEmptyString(value.operation_type) &&
    isNonEmptyString(value.status) &&
    isNonNegativeInt(value.attempt_count) &&
    isNullableString(value.reconciliation_outcome) &&
    isNonEmptyString(value.updated_at) &&
    isNonEmptyString(value.created_at)
  );
}

export function isValidDashboardSummary(value: unknown): value is DashboardSummary {
  if (!isObjectRecord(value)) {
    return false;
  }
  if (!isNonEmptyString(value.generated_at)) {
    return false;
  }
  const ndrSummary = value.ndr_summary;
  const recoverySummary = value.recovery_summary;
  if (!isObjectRecord(ndrSummary) || !isObjectRecord(recoverySummary)) {
    return false;
  }

  const ndrSummaryValid =
    isNonNegativeInt(ndrSummary.total_cases) &&
    isNonNegativeInt(ndrSummary.open_cases) &&
    isNonNegativeInt(ndrSummary.active_recovery_cases) &&
    isNonNegativeInt(ndrSummary.terminal_cases);

  const recoverySummaryValid =
    isNonNegativeInt(recoverySummary.total_operations) &&
    isNonNegativeInt(recoverySummary.succeeded_operations) &&
    isNonNegativeInt(recoverySummary.failed_operations) &&
    isNonNegativeInt(recoverySummary.unknown_pending_reconciliation_operations) &&
    isNonNegativeInt(recoverySummary.in_progress_operations) &&
    isNonNegativeInt(recoverySummary.pending_operations) &&
    isNonNegativeInt(recoverySummary.reconciling_operations) &&
    isNonNegativeInt(recoverySummary.cancelled_operations);

  return (
    ndrSummaryValid &&
    recoverySummaryValid &&
    Array.isArray(value.ndr_by_status) &&
    value.ndr_by_status.every(isValidNdrStatusItem) &&
    Array.isArray(value.ndr_by_reason) &&
    value.ndr_by_reason.every(isValidNdrReasonItem) &&
    Array.isArray(value.recovery_by_status) &&
    value.recovery_by_status.every(isValidOperationStatusItem) &&
    Array.isArray(value.recovery_by_type) &&
    value.recovery_by_type.every(isValidOperationTypeBreakdownItem) &&
    Array.isArray(value.recent_ndrs) &&
    value.recent_ndrs.every(isValidRecentNdrItem) &&
    Array.isArray(value.recent_operations) &&
    value.recent_operations.every(isValidRecentOperationItem)
  );
}
