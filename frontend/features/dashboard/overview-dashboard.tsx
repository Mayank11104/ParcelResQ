"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  Archive,
  CheckCircle2,
  Clock3,
  FolderOpen,
  HelpCircle,
  PackageX,
  RefreshCw,
  Server,
  ShieldAlert,
  XCircle,
} from "lucide-react";
import {
  type ApiErrorBannerState,
  describeApiError,
  fetchBackendHealth,
  fetchDashboardSummary,
} from "@/features/dashboard/api";
import { formatIstDateTime } from "@/features/dashboard/formatters";
import { KpiCard, type KpiStatus } from "@/features/dashboard/kpi-card";
import { NdrReasonChart } from "@/features/dashboard/ndr-reason-chart";
import { RecentNdrTable } from "@/features/dashboard/recent-ndr-table";
import { RecentOperationsTable } from "@/features/dashboard/recent-operations-table";
import { RecoveryStatusChart } from "@/features/dashboard/recovery-status-chart";
import type {
  BackendHealthStatus,
  DashboardPanelStatus,
  DashboardSummary,
} from "@/features/dashboard/types";

const AUTH_CLEARING_CODES = new Set([
  "OPS_CONFIG_MISSING",
  "BACKEND_UNAUTHORIZED",
  "BACKEND_FORBIDDEN",
]);

function getSystemStatusClasses(health: BackendHealthStatus | null): string {
  if (!health) {
    return "border-border-default bg-bg-chip text-text-secondary";
  }
  if (health.ok) {
    return "border-border-default bg-bg-panel text-text-primary";
  }
  if (health.status === "degraded") {
    return "border-[#D9A726]/40 bg-butter/80 text-text-primary";
  }
  return "border-[#D64545]/40 bg-error/25 text-text-primary";
}

function getSystemStatusLabel(
  health: BackendHealthStatus | null,
  checking: boolean,
): string {
  if (checking && !health) {
    return "System Status: Checking...";
  }
  if (!health) {
    return "System Status: Unknown";
  }
  if (health.ok) {
    return "System Status: Responding";
  }
  if (health.status === "degraded") {
    return "System Status: Partial Delay";
  }
  return "System Status: Unavailable";
}

function getDashboardDataBadgeMeta(args: {
  loading: boolean;
  summary: DashboardSummary | null;
  error: ApiErrorBannerState | null;
}): { label: string; classes: string } {
  const { loading, summary, error } = args;
  if (loading && !summary) {
    return {
      label: "Operational Data: Loading...",
      classes: "border-border-default bg-bg-chip text-text-secondary",
    };
  }
  if (summary && error) {
    return {
      label: "Operational Data: Update Delayed",
      classes: "border-[#D9A726]/40 bg-butter/80 text-text-primary",
    };
  }
  if (!summary && error) {
    return {
      label: "Operational Data: Unavailable",
      classes: "border-[#D64545]/40 bg-error/25 text-text-primary",
    };
  }
  return {
    label: "Operational Data: Up to Date",
    classes: "border-text-accent/25 bg-mint/35 text-text-accent",
  };
}

export function resolvePanelStatus(options: {
  isLoading: boolean;
  summary: DashboardSummary | null;
  error: ApiErrorBannerState | null;
  hasData: boolean;
}): DashboardPanelStatus {
  if (options.isLoading && !options.summary) {
    return "loading";
  }
  if (!options.summary) {
    return "unavailable";
  }
  return options.hasData ? "ready" : "empty";
}

export function resolveKpiStatus(options: {
  isLoading: boolean;
  summary: DashboardSummary | null;
}): KpiStatus {
  if (options.isLoading && !options.summary) {
    return "loading";
  }
  if (!options.summary) {
    return "unavailable";
  }
  return "ready";
}

export function OverviewDashboard() {
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [health, setHealth] = useState<BackendHealthStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<ApiErrorBannerState | null>(null);
  const [lastUpdatedAt, setLastUpdatedAt] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const loadOverview = useCallback(async (isManualRefresh: boolean) => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    if (isManualRefresh) {
      setRefreshing(true);
    } else {
      setLoading(true);
    }

    const [healthResult, summaryResult] = await Promise.allSettled([
      fetchBackendHealth(controller.signal),
      fetchDashboardSummary(8, controller.signal),
    ]);

    if (controller.signal.aborted) {
      return;
    }

    if (healthResult.status === "fulfilled") {
      setHealth(healthResult.value);
    }

    if (summaryResult.status === "fulfilled") {
      setSummary(summaryResult.value);
      setError(null);
      setLastUpdatedAt(new Date().toISOString());
    } else {
      const described = describeApiError(
        summaryResult.reason,
        "Operational data unavailable",
      );
      if (AUTH_CLEARING_CODES.has(described.code)) {
        setSummary(null);
        setLastUpdatedAt(null);
      }
      setError(described);
    }

    setLoading(false);
    setRefreshing(false);
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadOverview(false);
    }, 0);
    return () => {
      window.clearTimeout(timer);
      abortRef.current?.abort();
    };
  }, [loadOverview]);

  const handleRefresh = useCallback(() => {
    void loadOverview(true);
  }, [loadOverview]);

  const isFetchingWithoutSummary = (loading || refreshing) && !summary;
  const isStaleData = Boolean(error && summary);
  const isMetricsUnavailable = Boolean(!loading && !refreshing && !summary);

  const kpiStatus = resolveKpiStatus({
    isLoading: isFetchingWithoutSummary,
    summary,
  });

  const ndrReasonStatus = resolvePanelStatus({
    isLoading: isFetchingWithoutSummary,
    summary,
    error,
    hasData: Boolean(
      summary &&
        (summary.ndr_summary.total_cases > 0 || summary.ndr_by_reason.length > 0),
    ),
  });

  const recoveryChartStatus = resolvePanelStatus({
    isLoading: isFetchingWithoutSummary,
    summary,
    error,
    hasData: Boolean(summary && summary.recovery_summary.total_operations > 0),
  });

  const recentNdrStatus = resolvePanelStatus({
    isLoading: isFetchingWithoutSummary,
    summary,
    error,
    hasData: Boolean(summary && summary.recent_ndrs.length > 0),
  });

  const recentOpsStatus = resolvePanelStatus({
    isLoading: isFetchingWithoutSummary,
    summary,
    error,
    hasData: Boolean(summary && summary.recent_operations.length > 0),
  });

  const dataBadge = getDashboardDataBadgeMeta({
    loading: loading || refreshing,
    summary,
    error,
  });

  return (
    <div className="space-y-13">
      {/* Data Freshness & System Status Header */}
      <section
        aria-label="Operational overview status and refresh controls"
        className="rounded-lg border border-border-subtle bg-bg-card p-11 sm:p-13"
      >
        <div className="flex flex-col gap-9 lg:flex-row lg:items-center lg:justify-between">
          <div className="min-w-0 space-y-4">
            <div className="flex flex-wrap items-center gap-6">
              <span
                className={`inline-flex items-center gap-4 rounded-pill border px-9 py-3 text-xs font-semibold ${getSystemStatusClasses(health)}`}
              >
                <Server className="h-[14px] w-[14px]" aria-hidden="true" />
                <span>
                  {getSystemStatusLabel(health, isFetchingWithoutSummary || refreshing)}
                </span>
              </span>

              <span
                className={`inline-flex items-center gap-4 rounded-pill border px-9 py-3 text-xs font-semibold ${dataBadge.classes}`}
              >
                {isMetricsUnavailable ? (
                  <ShieldAlert className="h-[14px] w-[14px]" aria-hidden="true" />
                ) : isStaleData ? (
                  <AlertTriangle className="h-[14px] w-[14px]" aria-hidden="true" />
                ) : (
                  <Activity className="h-[14px] w-[14px]" aria-hidden="true" />
                )}
                <span>{dataBadge.label}</span>
              </span>
            </div>

            <div className="space-y-2">
              <h2 className="text-3xl font-semibold tracking-tight text-text-primary sm:text-4xl">
                Operations Overview
              </h2>
              <p className="max-w-[72ch] text-sm leading-body text-text-secondary sm:text-md">
                Monitor failed deliveries, recovery progress, and actions requiring attention.
                System status shows whether ParcelResQ services are responding; delivery updates may occasionally be delayed.
              </p>
            </div>
          </div>

          <div className="flex flex-col gap-6 sm:flex-row sm:items-center lg:shrink-0">
            <div className="rounded-md border border-border-subtle bg-bg-page px-9 py-6 text-xs text-text-secondary">
              <div className="flex items-center gap-3 font-medium text-text-primary">
                <Clock3
                  className="h-[13px] w-[13px] text-text-accent"
                  aria-hidden="true"
                />
                <span>
                  {isFetchingWithoutSummary
                    ? "Last updated: Loading..."
                    : isMetricsUnavailable
                      ? "Last updated: Unavailable"
                      : `Last updated: ${lastUpdatedAt ? formatIstDateTime(lastUpdatedAt) : "Unavailable"}`}
                </span>
              </div>
              {summary?.generated_at ? (
                <div className="mt-2 tabular-nums">
                  {isStaleData
                    ? `Previous snapshot from ${formatIstDateTime(summary.generated_at)}`
                    : `As of ${formatIstDateTime(summary.generated_at)}`}
                </div>
              ) : isMetricsUnavailable ? (
                <div className="mt-2 text-text-secondary">
                  Operational summary unavailable
                </div>
              ) : null}
            </div>

            <button
              type="button"
              onClick={handleRefresh}
              disabled={isFetchingWithoutSummary || refreshing}
              className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center gap-4 rounded-md border border-border-default bg-bg-card px-11 text-sm font-semibold text-text-primary transition-colors duration-instant hover:bg-bg-strong disabled:cursor-not-allowed disabled:opacity-60"
            >
              <RefreshCw
                className={`h-[16px] w-[16px] text-text-accent ${isFetchingWithoutSummary || refreshing ? "animate-spin" : ""}`}
                aria-hidden="true"
              />
              <span>
                {isFetchingWithoutSummary || refreshing
                  ? "Refreshing..."
                  : "Refresh"}
              </span>
            </button>
          </div>
        </div>
      </section>

      {/* Alert Banner */}
      {error ? (
        <div
          role="alert"
          className="flex flex-col gap-7 rounded-lg border border-[#D64545]/40 bg-error/15 p-11 sm:flex-row sm:items-center sm:justify-between sm:p-13"
        >
          <div className="flex min-w-0 items-start gap-6">
            <AlertCircle
              className="mt-1 h-[20px] w-[20px] shrink-0 text-[#991B1B]"
              aria-hidden="true"
            />
            <div className="min-w-0 space-y-2">
              <p className="text-md font-semibold text-text-primary">
                {summary ? `Refresh incomplete — ${error.title}` : error.title}
              </p>
              <p className="text-sm text-text-primary/85 break-words">
                {error.message}
              </p>
              {error.retryAfterSeconds !== undefined ? (
                <p className="text-xs font-medium text-text-primary">
                  Recommended wait: about {error.retryAfterSeconds}s before trying again.
                </p>
              ) : null}
            </div>
          </div>

          <button
            type="button"
            onClick={handleRefresh}
            disabled={refreshing || isFetchingWithoutSummary}
            className="inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-md border border-border-strong bg-bg-card px-11 text-sm font-semibold text-text-primary transition-colors duration-instant hover:bg-bg-strong disabled:opacity-60"
          >
            Try Again
          </button>
        </div>
      ) : null}

      {/* Key Operational Indicators */}
      <section aria-labelledby="kpi-section-heading" className="space-y-9">
        <div className="flex flex-wrap items-baseline justify-between gap-4">
          <h3
            id="kpi-section-heading"
            className="text-lg font-semibold text-text-primary"
          >
            Key Operational Indicators
          </h3>
          <span className="text-xs text-text-secondary">
            {isMetricsUnavailable
              ? "Metrics will appear once operational data is available"
              : "Counts reflect current failed delivery and recovery statuses"}
          </span>
        </div>

        <div className="grid grid-cols-1 gap-9 sm:grid-cols-2 lg:grid-cols-4">
          <KpiCard
            label="Failed Delivery Cases"
            value={summary ? summary.ndr_summary.total_cases : null}
            status={kpiStatus}
            explanation="Total failed delivery cases currently tracked in your workspace."
            icon={PackageX}
            tone="default"
            href="/ndr"
            linkLabel="View all cases"
          />
          <KpiCard
            label="Cases Requiring Attention"
            value={summary ? summary.ndr_summary.open_cases : null}
            status={kpiStatus}
            explanation="Open cases waiting for customer follow-up or delivery desk action."
            icon={FolderOpen}
            tone="butter"
            href="/ndr"
            linkLabel="Review open cases"
          />
          <KpiCard
            label="Recovery in Progress"
            value={summary ? summary.ndr_summary.active_recovery_cases : null}
            status={kpiStatus}
            explanation="Cases with a scheduled reattempt or pending payment request (not yet delivered)."
            icon={Clock3}
            tone="lilac"
          />
          <KpiCard
            label="Closed Cases"
            value={summary ? summary.ndr_summary.terminal_cases : null}
            status={kpiStatus}
            explanation="Cases closed, confirmed as returned to origin, or opted out (does not guarantee delivery)."
            icon={Archive}
            tone="mint"
          />
          <KpiCard
            label="Recovery Actions"
            value={summary ? summary.recovery_summary.total_operations : null}
            status={kpiStatus}
            explanation="Total recovery instructions submitted to the delivery partner."
            icon={Activity}
            tone="default"
            href="/operations"
            linkLabel="View activity"
          />
          <KpiCard
            label="Actions Confirmed"
            value={summary ? summary.recovery_summary.succeeded_operations : null}
            status={kpiStatus}
            explanation="Recovery actions confirmed as accepted by the delivery partner."
            icon={CheckCircle2}
            tone="mint"
            href="/recovery"
            linkLabel="View recovery"
          />
          <KpiCard
            label="Failed Actions"
            value={summary ? summary.recovery_summary.failed_operations : null}
            status={kpiStatus}
            explanation="Recovery actions that were rejected or could not be completed."
            icon={XCircle}
            tone="danger"
          />
          <KpiCard
            label="Awaiting Confirmation"
            value={
              summary
                ? summary.recovery_summary.unknown_pending_reconciliation_operations
                : null
            }
            status={kpiStatus}
            explanation="Actions waiting for final delivery partner confirmation before any retry."
            icon={HelpCircle}
            tone="coral"
          />
        </div>
      </section>

      {/* Distributions */}
      <div className="grid grid-cols-1 gap-11 xl:grid-cols-2">
        <NdrReasonChart
          status={ndrReasonStatus}
          reasons={summary?.ndr_by_reason ?? []}
          statuses={summary?.ndr_by_status ?? []}
          totalCases={summary ? summary.ndr_summary.total_cases : null}
          onRetry={handleRefresh}
        />
        <RecoveryStatusChart
          status={recoveryChartStatus}
          byStatus={summary?.recovery_by_status ?? []}
          byType={summary?.recovery_by_type ?? []}
          totalOperations={
            summary ? summary.recovery_summary.total_operations : null
          }
          onRetry={handleRefresh}
        />
      </div>

      {/* Recent Activity */}
      <div className="grid grid-cols-1 gap-11 2xl:grid-cols-2">
        <RecentNdrTable
          status={recentNdrStatus}
          items={summary?.recent_ndrs ?? []}
          onRetry={handleRefresh}
        />
        <RecentOperationsTable
          status={recentOpsStatus}
          items={summary?.recent_operations ?? []}
          onRetry={handleRefresh}
        />
      </div>
    </div>
  );
}
