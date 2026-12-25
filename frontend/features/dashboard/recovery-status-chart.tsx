import { AlertCircle } from "lucide-react";
import {
  formatNumber,
  formatOperationTypeLabel,
  formatPercent,
  getBadgeToneClasses,
  getOperationStatusMeta,
} from "@/features/dashboard/formatters";
import type {
  DashboardPanelStatus,
  OperationStatusCountItem,
  OperationTypeBreakdownItem,
} from "@/features/dashboard/types";

interface RecoveryStatusChartProps {
  status: DashboardPanelStatus;
  byStatus: OperationStatusCountItem[];
  byType: OperationTypeBreakdownItem[];
  totalOperations: number | null;
  onRetry?: () => void;
}

function getStatusBarColor(status: string): string {
  switch (status) {
    case "SUCCEEDED":
      return "bg-[#254B47]";
    case "FAILED":
      return "bg-[#B91C1C]";
    case "UNKNOWN_PENDING_RECONCILIATION":
      return "bg-[#C2410C]";
    case "RECONCILING":
      return "bg-[#B45309]";
    case "IN_PROGRESS":
      return "bg-[#6D28D9]";
    case "PENDING":
      return "bg-[#66706D]";
    case "CANCELLED":
    default:
      return "bg-[#9CA3AF]";
  }
}

export function RecoveryStatusChart({
  status,
  byStatus,
  byType,
  totalOperations,
  onRetry,
}: RecoveryStatusChartProps) {
  const safeTotal = totalOperations ?? 0;

  let badgeText = "Total: —";
  if (status === "loading") {
    badgeText = "Total: Loading...";
  } else if (status === "unavailable" || totalOperations === null) {
    badgeText = "Total: —";
  } else {
    badgeText = `Total: ${formatNumber(safeTotal)}`;
  }

  return (
    <section
      aria-labelledby="recovery-distribution-heading"
      className="flex h-full flex-col justify-between gap-11 rounded-lg border border-border-subtle bg-bg-card p-11 sm:p-13"
    >
      <div className="space-y-9">
        <div className="flex flex-wrap items-start justify-between gap-6">
          <div className="min-w-0 space-y-2">
            <h2
              id="recovery-distribution-heading"
              className="text-xl font-semibold text-text-primary sm:text-2xl"
            >
              Recovery Actions Summary
            </h2>
            <p className="text-sm text-text-secondary">
              Breakdown of recovery actions by confirmation status and action type. Actions awaiting partner confirmation are tracked separately from confirmed actions.
            </p>
          </div>
          <span className="inline-flex shrink-0 items-center rounded-pill border border-border-subtle bg-bg-panel px-9 py-3 text-xs font-medium tabular-nums text-text-primary">
            {badgeText}
          </span>
        </div>

        {status === "loading" ? (
          <div className="space-y-9" aria-label="Loading recovery actions summary">
            {[1, 2, 3, 4].map((row) => (
              <div key={row} className="space-y-4">
                <div className="h-[14px] w-1/2 animate-pulse rounded-sm bg-bg-chip" />
                <div className="h-[10px] w-full animate-pulse rounded-pill bg-bg-panel" />
              </div>
            ))}
          </div>
        ) : status === "unavailable" ? (
          <div className="rounded-md border border-[#D64545]/30 bg-bg-page px-11 py-13 text-center">
            <div className="mx-auto flex max-w-[46ch] flex-col items-center gap-4">
              <AlertCircle
                className="h-[20px] w-[20px] text-[#991B1B]"
                aria-hidden="true"
              />
              <p className="text-md font-semibold text-text-primary">
                Recovery summary unavailable
              </p>
              <p className="text-sm text-text-secondary">
                We couldn&apos;t load recovery action totals right now. Please try refreshing.
              </p>
              {onRetry ? (
                <button
                  type="button"
                  onClick={onRetry}
                  className="mt-4 inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-md border border-border-default bg-bg-card px-11 text-sm font-semibold text-text-primary transition-colors duration-instant hover:bg-bg-strong"
                >
                  Try Again
                </button>
              ) : null}
            </div>
          </div>
        ) : status === "empty" ? (
          <div className="rounded-md border border-dashed border-border-default bg-bg-page px-11 py-13 text-center">
            <p className="text-md font-medium text-text-primary">
              No recovery activity yet
            </p>
            <p className="mt-3 text-sm text-text-secondary">
              Reattempts, address updates, prepaid requests, customer opt-outs, and return confirmations will appear here once submitted.
            </p>
          </div>
        ) : (
          <>
            <div className="space-y-6">
              <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary">
                By Status
              </p>
              <div
                className="space-y-7"
                role="list"
                aria-label="Recovery actions by status"
              >
                {byStatus.map((item) => {
                  const meta = getOperationStatusMeta(item.status);
                  const pctWidth =
                    safeTotal > 0 && item.count > 0
                      ? Math.max(4, Math.round((item.count / safeTotal) * 100))
                      : 0;

                  return (
                    <div key={item.status} role="listitem" className="space-y-3">
                      <div className="flex flex-wrap items-center justify-between gap-4">
                        <div className="flex min-w-0 items-center gap-4">
                          <span
                            className={`inline-flex items-center rounded-pill border px-7 py-2 text-xs font-medium ${getBadgeToneClasses(meta.tone)}`}
                          >
                            {meta.label}
                          </span>
                        </div>
                        <div className="flex items-baseline gap-4 tabular-nums">
                          <span className="text-md font-semibold text-text-primary">
                            {formatNumber(item.count)}
                          </span>
                          <span className="text-xs text-text-secondary">
                            {formatPercent(item.count, safeTotal)}
                          </span>
                        </div>
                      </div>
                      <div
                        className="h-[8px] w-full overflow-hidden rounded-pill bg-bg-panel"
                        aria-hidden="true"
                      >
                        <div
                          className={`h-full rounded-pill transition-all duration-fast ${getStatusBarColor(item.status)}`}
                          style={{ width: `${pctWidth}%` }}
                        />
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>

            <div className="border-t border-border-subtle pt-9">
              <p className="mb-6 text-xs font-semibold uppercase tracking-wide text-text-secondary">
                By Action Type
              </p>

              <div className="space-y-6">
                {byType.map((row) => (
                  <div
                    key={row.operation_type}
                    className="rounded-md border border-border-subtle bg-bg-page p-9"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-4">
                      <span className="text-md font-medium text-text-primary">
                        {formatOperationTypeLabel(row.operation_type)}
                      </span>
                      <span className="text-sm font-semibold tabular-nums text-text-primary">
                        {formatNumber(row.total)} total
                      </span>
                    </div>

                    <div className="mt-6 flex flex-wrap gap-4 text-xs">
                      {row.succeeded > 0 ? (
                        <span className="rounded-pill border border-text-accent/20 bg-mint/35 px-7 py-2 font-medium tabular-nums text-text-accent">
                          Confirmed: {formatNumber(row.succeeded)}
                        </span>
                      ) : null}
                      {row.failed > 0 ? (
                        <span className="rounded-pill border border-[#D64545]/35 bg-error/25 px-7 py-2 font-medium tabular-nums text-text-primary">
                          Failed: {formatNumber(row.failed)}
                        </span>
                      ) : null}
                      {row.unknown_pending_reconciliation > 0 ? (
                        <span className="rounded-pill border border-[#D96846]/35 bg-coral/30 px-7 py-2 font-medium tabular-nums text-text-primary">
                          Awaiting Confirmation:{" "}
                          {formatNumber(row.unknown_pending_reconciliation)}
                        </span>
                      ) : null}
                      {row.in_progress + row.reconciling + row.pending > 0 ? (
                        <span className="rounded-pill border border-[#8A70DB]/35 bg-lilac/35 px-7 py-2 font-medium tabular-nums text-text-primary">
                          In Progress:{" "}
                          {formatNumber(
                            row.in_progress + row.reconciling + row.pending,
                          )}
                        </span>
                      ) : null}
                      {row.cancelled > 0 ? (
                        <span className="rounded-pill border border-border-default bg-bg-chip px-7 py-2 font-medium tabular-nums text-text-primary">
                          Cancelled: {formatNumber(row.cancelled)}
                        </span>
                      ) : null}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </>
        )}
      </div>
    </section>
  );
}
