"use client";

import { useCallback, useEffect, useState } from "react";
import { BarChart3, Info, RefreshCw } from "lucide-react";

interface ReasonBucket {
  reason_code: string;
  total_ndrs: number;
  confirmed_recoveries: number;
  delivered_shipments: number;
}

interface AnalyticsPayload {
  generated_at: string;
  total_ndrs_received: number;
  eligible_ndrs: number;
  customers_contacted: number;
  customers_responded: number;
  customer_response_rate: number | null;
  customer_accepted_recovery: number;
  confirmed_tms_actions: number;
  reattempts_scheduled: number;
  prepaid_conversions_confirmed: number;
  address_corrections_confirmed: number;
  courier_attempts: number;
  delivered_shipments: number;
  verified_rto_avoided: number;
  failed_recoveries: number;
  avg_resolution_hours: number | null;
  by_reason: ReasonBucket[];
  metric_definitions: Record<string, string>;
}

type RangePreset = "all" | "today" | "7d" | "30d" | "custom";

function computePresetDates(preset: RangePreset): { from?: string; to?: string } {
  const now = new Date();
  if (preset === "today") {
    const start = new Date(now);
    start.setUTCHours(0, 0, 0, 0);
    return { from: start.toISOString(), to: now.toISOString() };
  }
  if (preset === "7d") {
    return { from: new Date(now.getTime() - 7 * 86_400_000).toISOString(), to: now.toISOString() };
  }
  if (preset === "30d") {
    return { from: new Date(now.getTime() - 30 * 86_400_000).toISOString(), to: now.toISOString() };
  }
  return {};
}

export function AnalyticsView() {
  const [data, setData] = useState<AnalyticsPayload | null>(null);
  const [preset, setPreset] = useState<RangePreset>("all");
  const [customFrom, setCustomFrom] = useState("");
  const [customTo, setCustomTo] = useState("");
  const [reasonCode, setReasonCode] = useState("");
  const [recoveryStatus, setRecoveryStatus] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadAnalytics = useCallback(async () => {
    setLoading(true);
    setError(null);
    const qs = new URLSearchParams();
    if (preset === "custom") {
      if (customFrom) qs.set("date_from", `${customFrom}T00:00:00Z`);
      if (customTo) qs.set("date_to", `${customTo}T23:59:59Z`);
    } else {
      const range = computePresetDates(preset);
      if (range.from) qs.set("date_from", range.from);
      if (range.to) qs.set("date_to", range.to);
    }
    if (reasonCode.trim()) qs.set("reason_code", reasonCode.trim());
    if (recoveryStatus.trim()) qs.set("recovery_status", recoveryStatus.trim());

    try {
      const res = await fetch(`/api/analytics/summary?${qs.toString()}`, { cache: "no-store" });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { error?: string };
        throw new Error(body.error || "Unable to load analytics right now.");
      }
      setData((await res.json()) as AnalyticsPayload);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load analytics.");
    } finally {
      setLoading(false);
    }
  }, [preset, customFrom, customTo, reasonCode, recoveryStatus]);

  useEffect(() => {
    let cancelled = false;
    const qs = new URLSearchParams();
    if (preset === "custom") {
      if (customFrom) qs.set("date_from", `${customFrom}T00:00:00Z`);
      if (customTo) qs.set("date_to", `${customTo}T23:59:59Z`);
    } else {
      const range = computePresetDates(preset);
      if (range.from) qs.set("date_from", range.from);
      if (range.to) qs.set("date_to", range.to);
    }
    if (reasonCode.trim()) qs.set("reason_code", reasonCode.trim());
    if (recoveryStatus.trim()) qs.set("recovery_status", recoveryStatus.trim());

    void fetch(`/api/analytics/summary?${qs.toString()}`, { cache: "no-store" })
      .then(async (res) => {
        if (!res.ok) {
          const body = (await res.json().catch(() => ({}))) as { error?: string };
          throw new Error(body.error || "Unable to load analytics right now.");
        }
        return (await res.json()) as AnalyticsPayload;
      })
      .then((payload) => {
        if (!cancelled) {
          setData(payload);
          setError(null);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Unable to load analytics.");
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [preset, customFrom, customTo, reasonCode, recoveryStatus]);

  const metrics: Array<{ label: string; value: string; note: string }> = [
    { label: "Total delivery issues", value: data ? String(data.total_ndrs_received) : "—", note: "Persisted cases" },
    { label: "Currently eligible", value: data ? String(data.eligible_ndrs) : "—", note: "Open, fresh, not opted out" },
    { label: "Customers contacted", value: data ? String(data.customers_contacted) : "—", note: "Explicitly activated" },
    {
      label: "Response rate",
      value: data?.customer_response_rate != null ? `${data.customer_response_rate}%` : "—",
      note: "Replied / contacted",
    },
    { label: "Accepted by customer", value: data ? String(data.customer_accepted_recovery) : "—", note: "Separate from courier success" },
    { label: "Confirmed courier actions", value: data ? String(data.confirmed_tms_actions) : "—", note: "Partner confirmed" },
    { label: "Reattempts scheduled", value: data ? String(data.reattempts_scheduled) : "—", note: "Not yet delivered" },
    { label: "Prepaid confirmed", value: data ? String(data.prepaid_conversions_confirmed) : "—", note: "Partner confirmed" },
    { label: "Address updates confirmed", value: data ? String(data.address_corrections_confirmed) : "—", note: "Partner confirmed" },
    { label: "Recorded courier attempts", value: data ? String(data.courier_attempts) : "—", note: "Sum of attempts" },
    { label: "Delivered shipments", value: data ? String(data.delivered_shipments) : "—", note: "Authoritative status" },
    { label: "Verified RTO avoided", value: data ? String(data.verified_rto_avoided) : "—", note: "Confirmed recovery + delivered" },
    { label: "Failed recoveries", value: data ? String(data.failed_recoveries) : "—", note: "Confirmed failure" },
    {
      label: "Avg resolution time",
      value: data?.avg_resolution_hours != null ? `${data.avg_resolution_hours} h` : "—",
      note: "Resolved conversations",
    },
  ];

  const maxReasonTotal = Math.max(
    1,
    ...(data?.by_reason.map((b) => b.total_ndrs) ?? [1]),
  );

  return (
    <div className="space-y-11">
      <div className="flex flex-wrap items-start justify-between gap-6">
        <div className="min-w-0">
          <h1 className="text-xl font-semibold text-text-primary">Analytics</h1>
          <p className="mt-2 max-w-[68ch] text-sm text-text-secondary">
            Verified outcomes computed strictly from saved records. Customer intent, scheduled requests, and delivered shipments are tracked separately.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadAnalytics()}
          disabled={loading}
          className="inline-flex min-h-[44px] items-center gap-3 rounded-md border border-border-default bg-bg-card px-9 text-xs font-semibold text-text-primary hover:bg-bg-chip disabled:opacity-60"
        >
          <RefreshCw aria-hidden="true" className="h-7 w-7" />
          <span>Refresh</span>
        </button>
      </div>

      <section className="rounded-lg border border-border-subtle bg-bg-card p-8 flex flex-wrap items-end gap-5">
        <div className="flex flex-wrap gap-2">
          {(
            [
              ["all", "All time"],
              ["today", "Today"],
              ["7d", "Last 7 days"],
              ["30d", "Last 30 days"],
              ["custom", "Custom"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              onClick={() => setPreset(id)}
              className={`min-h-[40px] rounded-md border px-7 text-xs font-medium ${
                preset === id
                  ? "border-border-default bg-bg-panel text-text-primary font-semibold"
                  : "border-border-subtle bg-bg-card text-text-secondary hover:bg-bg-chip"
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {preset === "custom" ? (
          <>
            <input
              type="date"
              aria-label="Start date"
              value={customFrom}
              onChange={(e) => setCustomFrom(e.target.value)}
              className="min-h-[40px] rounded-md border border-border-default bg-bg-page px-6 text-xs"
            />
            <input
              type="date"
              aria-label="End date"
              value={customTo}
              onChange={(e) => setCustomTo(e.target.value)}
              className="min-h-[40px] rounded-md border border-border-default bg-bg-page px-6 text-xs"
            />
          </>
        ) : null}

        <input
          type="text"
          aria-label="Filter by reason"
          value={reasonCode}
          onChange={(e) => setReasonCode(e.target.value)}
          placeholder="Reason (optional)"
          className="min-h-[40px] rounded-md border border-border-default bg-bg-page px-6 text-xs"
        />
        <select
          aria-label="Filter by issue status"
          value={recoveryStatus}
          onChange={(e) => setRecoveryStatus(e.target.value)}
          className="min-h-[40px] rounded-md border border-border-default bg-bg-page px-6 text-xs"
        >
          <option value="">All issue statuses</option>
          <option value="open">Open</option>
          <option value="reattempt_scheduled">Reattempt scheduled</option>
          <option value="address_updated">Address updated</option>
          <option value="prepaid_pending">Prepaid pending</option>
          <option value="rto_confirmed">Returned to sender</option>
          <option value="opted_out">Opted out</option>
        </select>
      </section>

      {error ? (
        <div role="alert" className="rounded-lg border border-border-default bg-bg-card p-10 text-sm text-text-secondary">
          {error}
        </div>
      ) : null}

      <section aria-label="Verified recovery metrics" className="grid grid-cols-2 gap-6 sm:grid-cols-3 lg:grid-cols-5">
        {metrics.map((m) => (
          <div key={m.label} className="rounded-lg border border-border-subtle bg-bg-card p-8">
            <p className="text-xs font-medium text-text-secondary">{m.label}</p>
            <p className="mt-3 text-2xl font-semibold tabular-nums text-text-primary">{loading && !data ? "—" : m.value}</p>
            <p className="mt-1 text-[11px] text-text-tertiary">{m.note}</p>
          </div>
        ))}
      </section>

      <section aria-label="Delivery issues by reason" className="rounded-lg border border-border-subtle bg-bg-card p-10">
        <div className="mb-7 flex items-center gap-3">
          <BarChart3 aria-hidden="true" className="h-7 w-7 text-text-accent" />
          <h2 className="text-base font-semibold text-text-primary">Breakdown by Failure Reason</h2>
        </div>
        {!data || data.by_reason.length === 0 ? (
          <p className="py-10 text-center text-sm text-text-secondary">
            No delivery issues found for this date range.
          </p>
        ) : (
          <div className="space-y-6">
            {data.by_reason.map((bucket) => (
              <div key={bucket.reason_code} className="space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <span className="font-medium text-text-primary">
                    {bucket.reason_code.replaceAll("_", " ")}
                  </span>
                  <span className="tabular-nums text-text-secondary">
                    {bucket.total_ndrs} issues · {bucket.confirmed_recoveries} confirmed · {bucket.delivered_shipments} delivered
                  </span>
                </div>
                <div className="h-3 w-full overflow-hidden rounded-pill bg-bg-panel">
                  <div
                    className="h-full rounded-pill bg-text-accent"
                    style={{ width: `${Math.max(4, Math.round((bucket.total_ndrs / maxReasonTotal) * 100))}%` }}
                  />
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {data ? (
        <section aria-label="Metric definitions" className="rounded-lg border border-border-default bg-bg-panel/60 p-9">
          <div className="mb-5 flex items-center gap-3 text-xs font-semibold text-text-primary">
            <Info aria-hidden="true" className="h-6 w-6 text-text-accent" />
            <span>How These Metrics Are Counted</span>
          </div>
          <ul className="grid grid-cols-1 gap-4 text-[11px] text-text-secondary md:grid-cols-2">
            {Object.entries(data.metric_definitions).map(([k, v]) => (
              <li key={k}>
                <strong className="font-semibold text-text-primary">{k.replaceAll("_", " ")}:</strong> {v}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}
