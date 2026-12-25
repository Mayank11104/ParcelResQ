import { AlertCircle } from "lucide-react";
import {
  formatNumber,
  formatPercent,
  formatReasonLabel,
  getBadgeToneClasses,
  getNdrStatusMeta,
} from "@/features/dashboard/formatters";
import type {
  DashboardPanelStatus,
  NdrReasonCountItem,
  NdrStatusCountItem,
} from "@/features/dashboard/types";

interface NdrReasonChartProps {
  status: DashboardPanelStatus;
  reasons: NdrReasonCountItem[];
  statuses: NdrStatusCountItem[];
  totalCases: number | null;
  onRetry?: () => void;
}

const BAR_COLORS = [
  "bg-[#254B47]",
  "bg-[#0F766E]",
  "bg-[#B45309]",
  "bg-[#6D28D9]",
  "bg-[#B91C1C]",
  "bg-[#66706D]",
];

export function NdrReasonChart({
  status,
  reasons,
  statuses,
  totalCases,
  onRetry,
}: NdrReasonChartProps) {
  const maxReasonCount = reasons.reduce(
    (max, item) => (item.count > max ? item.count : max),
    0,
  );
  const safeTotal = totalCases ?? 0;

  let badgeText = "Total: —";
  if (status === "loading") {
    badgeText = "Total: Loading...";
  } else if (status === "unavailable" || totalCases === null) {
    badgeText = "Total: —";
  } else {
    badgeText = `Total: ${formatNumber(safeTotal)}`;
  }

  return (
    <section
      aria-labelledby="ndr-distribution-heading"
      className="flex h-full flex-col justify-between gap-11 rounded-lg border border-border-subtle bg-bg-card p-11 sm:p-13"
    >
      <div className="space-y-9">
        <div className="flex flex-wrap items-start justify-between gap-6">
          <div className="min-w-0 space-y-2">
            <h2
              id="ndr-distribution-heading"
              className="text-xl font-semibold text-text-primary sm:text-2xl"
            >
              Why Deliveries Failed
            </h2>
            <p className="text-sm text-text-secondary">
              See the main reasons customers could not receive their deliveries.
            </p>
          </div>
          <span className="inline-flex shrink-0 items-center rounded-pill border border-border-subtle bg-bg-panel px-9 py-3 text-xs font-medium tabular-nums text-text-primary">
            {badgeText}
          </span>
        </div>

        {status === "loading" ? (
          <div className="space-y-9" aria-label="Loading delivery failure reasons">
            {[1, 2, 3, 4].map((row) => (
              <div key={row} className="space-y-4">
                <div className="h-[14px] w-2/3 animate-pulse rounded-sm bg-bg-chip" />
                <div className="h-[10px] w-full animate-pulse rounded-pill bg-bg-panel" />
              </div>
            ))}
          </div>
        ) : status === "unavailable" ? (
          <div className="rounded-md border border-[#D64545]/30 bg-bg-page px-11 py-13 text-center">
            <div className="mx-auto flex max-w-[44ch] flex-col items-center gap-4">
              <AlertCircle
                className="h-[20px] w-[20px] text-[#991B1B]"
                aria-hidden="true"
              />
              <p className="text-md font-semibold text-text-primary">
                Delivery reasons unavailable
              </p>
              <p className="text-sm text-text-secondary">
                We couldn&apos;t load failed delivery reasons right now. Please try refreshing.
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
        ) : status === "empty" || reasons.length === 0 ? (
          <div className="rounded-md border border-dashed border-border-default bg-bg-page px-11 py-13 text-center">
            <p className="text-md font-medium text-text-primary">
              No delivery issues found
            </p>
            <p className="mt-3 text-sm text-text-secondary">
              No failed deliveries have been recorded yet. Reasons will appear here as new delivery exceptions arrive.
            </p>
          </div>
        ) : (
          <div
            className="space-y-9"
            role="list"
            aria-label="Failed delivery counts by reason"
          >
            {reasons.map((item, idx) => {
              const widthPct =
                maxReasonCount > 0
                  ? Math.max(4, Math.round((item.count / maxReasonCount) * 100))
                  : 0;
              const barColor = BAR_COLORS[idx % BAR_COLORS.length];

              return (
                <div key={item.reason_code} role="listitem" className="space-y-3">
                  <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-2">
                    <div className="min-w-0">
                      <span className="text-md font-medium text-text-primary">
                        {formatReasonLabel(item.reason_code)}
                      </span>
                    </div>
                    <div className="flex shrink-0 items-baseline gap-4 tabular-nums">
                      <span className="text-md font-semibold text-text-primary">
                        {formatNumber(item.count)}
                      </span>
                      <span className="text-xs text-text-secondary">
                        {formatPercent(item.count, safeTotal)}
                      </span>
                    </div>
                  </div>
                  <div
                    className="h-[10px] w-full overflow-hidden rounded-pill bg-bg-panel"
                    aria-hidden="true"
                  >
                    <div
                      className={`h-full rounded-pill transition-all duration-fast ${barColor}`}
                      style={{ width: `${widthPct}%` }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {status === "ready" && statuses.length > 0 ? (
        <div className="border-t border-border-subtle pt-9">
          <p className="mb-6 text-xs font-semibold uppercase tracking-wide text-text-secondary">
            Delivery Case Status
          </p>
          <div className="flex flex-wrap gap-6">
            {statuses.map((item) => {
              const meta = getNdrStatusMeta(item.ndr_status);
              return (
                <span
                  key={item.ndr_status}
                  className={`inline-flex items-center gap-4 rounded-pill border px-9 py-3 text-xs font-medium ${getBadgeToneClasses(meta.tone)}`}
                >
                  <span>{meta.label}</span>
                  <span className="font-semibold tabular-nums">
                    {formatNumber(item.count)}
                  </span>
                </span>
              );
            })}
          </div>
        </div>
      ) : null}
    </section>
  );
}
