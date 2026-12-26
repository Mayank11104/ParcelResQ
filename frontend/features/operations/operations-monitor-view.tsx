"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  PauseCircle,
  PlayCircle,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";

interface OperationsHealthPayload {
  checked_at: string;
  backend: { status: string };
  database: { status: string; latency_ms: number | null };
  tms: { status: string; note: string; rate_limit_rpm: number };
  ingestion: {
    poller_enabled: boolean;
    interval_seconds: number;
    last_status: string;
    last_page_checkpoint: number;
    last_fetched_count: number;
    last_created_count: number;
    last_updated_count: number;
    last_success_at: string | null;
    last_error_code: string | null;
  };
  dispatcher: {
    enabled: boolean;
    interval_seconds: number;
    counts: Record<string, number>;
  };
  reminder_worker: {
    enabled: boolean;
    interval_seconds: number;
    due_count: number;
    last_run_at: string | null;
    last_run_status: string | null;
  };
  backfill: {
    id: string;
    status: string;
    current_page: number;
    last_completed_page: number;
    records_discovered: number;
    records_imported: number;
    records_skipped: number;
    records_failed: number;
    started_at: string | null;
    completed_at: string | null;
    last_error_code: string | null;
  } | null;
  messaging_transport: { status: string; note: string };
  ai: {
    status: string;
    region: string;
    residency_guard_enabled: boolean;
    india_resident_route_verified: boolean;
    note: string;
  };
  controls: {
    automated_contact_enabled_config: boolean;
    automated_contact_allowed: boolean;
    block_reason: string | null;
    global_paused: boolean | null;
    tenant_paused: boolean | null;
  };
}

interface BackfillJob {
  id: string;
  status_filter: string;
  per_page: number;
  status: string;
  current_page: number;
  last_completed_page: number;
  records_discovered: number;
  records_imported: number;
  records_skipped: number;
  records_failed: number;
  last_error_code: string | null;
  started_at: string | null;
  completed_at: string | null;
}

function formatIst(value: string | null | undefined): string {
  if (!value) return "—";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return "—";
  return new Intl.DateTimeFormat("en-IN", {
    timeZone: "Asia/Kolkata",
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  }).format(d);
}

function badgeTone(status: string): string {
  if (status === "ok") return "border-mint/60 bg-mint/20 text-text-primary";
  if (status === "residency_blocked" || status === "error" || status === "persisted_only") {
    return "border-text-accent/35 bg-text-accent/10 text-text-accent";
  }
  return "border-border-default bg-bg-chip text-text-secondary";
}

export function OperationsMonitorView() {
  const [health, setHealth] = useState<OperationsHealthPayload | null>(null);
  const [jobs, setJobs] = useState<BackfillJob[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [confirmAction, setConfirmAction] = useState<{
    title: string;
    detail: string;
    url: string;
    body: Record<string, unknown>;
  } | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [hRes, bRes] = await Promise.all([
        fetch("/api/operations/health", { cache: "no-store" }),
        fetch("/api/automation/backfill?limit=10", { cache: "no-store" }),
      ]);
      if (!hRes.ok || !bRes.ok) {
        const failed = !hRes.ok ? hRes : bRes;
        const body = (await failed.json().catch(() => ({}))) as { error?: string };
        throw new Error(body.error || "Unable to load operations health.");
      }
      setHealth((await hRes.json()) as OperationsHealthPayload);
      setJobs((await bRes.json()) as BackfillJob[]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load monitor data.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    void Promise.all([
      fetch("/api/operations/health", { cache: "no-store" }),
      fetch("/api/automation/backfill?limit=10", { cache: "no-store" }),
    ])
      .then(async ([hRes, bRes]) => {
        if (!hRes.ok || !bRes.ok) {
          const failed = !hRes.ok ? hRes : bRes;
          const body = (await failed.json().catch(() => ({}))) as { error?: string };
          throw new Error(body.error || "Unable to load operations health.");
        }
        return [
          (await hRes.json()) as OperationsHealthPayload,
          (await bRes.json()) as BackfillJob[],
        ] as const;
      })
      .then(([hData, bData]) => {
        if (!cancelled) {
          setHealth(hData);
          setJobs(bData);
          setError(null);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Unable to load monitor data.");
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
  }, []);

  async function executePost(url: string, body: Record<string, unknown>, okMsg: string) {
    setBusy(true);
    setToast(null);
    setConfirmAction(null);
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = (await res.json().catch(() => ({}))) as { error?: string };
      if (!res.ok) {
        throw new Error(data.error || "Action could not be completed.");
      }
      setToast(okMsg);
      await loadAll();
    } catch (err) {
      setToast(err instanceof Error ? err.message : "Request failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-11">
      <div className="flex flex-wrap items-start justify-between gap-6">
        <div className="min-w-0">
          <h1 className="text-xl font-semibold text-text-primary">Operations Monitor</h1>
          <p className="mt-2 max-w-[68ch] text-sm text-text-secondary">
            Honest service health, historical imports, background sync checkpoints, courier update queues, and durable safety switches.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadAll()}
          disabled={loading}
          className="inline-flex min-h-[44px] items-center gap-3 rounded-md border border-border-default bg-bg-card px-9 text-xs font-semibold text-text-primary hover:bg-bg-chip disabled:opacity-60"
        >
          <RefreshCw aria-hidden="true" className="h-7 w-7" />
          <span>Refresh</span>
        </button>
      </div>

      {toast ? (
        <div role="status" className="rounded-md border border-border-default bg-bg-card px-8 py-5 text-xs text-text-primary">
          {toast}
        </div>
      ) : null}

      {error ? (
        <div role="alert" className="rounded-lg border border-border-default bg-bg-card p-10 text-sm text-text-secondary">
          {error}
        </div>
      ) : null}

      <section aria-label="System health" className="grid grid-cols-1 gap-6 md:grid-cols-2 xl:grid-cols-3">
        <div className="rounded-lg border border-border-subtle bg-bg-card p-9 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-text-primary">Application &amp; Database</span>
            <Activity aria-hidden="true" className="h-7 w-7 text-text-accent" />
          </div>
          <div className="flex flex-wrap gap-3 text-[11px]">
            <span className={`rounded-pill border px-5 py-1 font-medium ${badgeTone(health?.backend.status ?? "unknown")}`}>
              App: {health?.backend.status === "ok" ? "Online" : "Checking"}
            </span>
            <span className={`rounded-pill border px-5 py-1 font-medium ${badgeTone(health?.database.status ?? "unknown")}`}>
              Database: {health?.database.status === "ok" ? `Connected (${health.database.latency_ms ?? 0} ms)` : health?.database.status ?? "Checking"}
            </span>
          </div>
        </div>

        <div className="rounded-lg border border-border-subtle bg-bg-card p-9 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-text-primary">Courier Partner API</span>
            <ShieldCheck aria-hidden="true" className="h-7 w-7 text-text-accent" />
          </div>
          <span className={`inline-flex rounded-pill border px-5 py-1 text-[11px] font-medium ${badgeTone("unprobed")}`}>
            Not live-probed ({health?.tms.rate_limit_rpm ?? 25} RPM cap)
          </span>
          <p className="text-[11px] text-text-secondary">
            {health?.tms.note ?? "External connectivity is checked on demand to preserve request limits."}
          </p>
        </div>

        <div className="rounded-lg border border-border-subtle bg-bg-card p-9 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-text-primary">AI &amp; Data Residency</span>
            <AlertTriangle aria-hidden="true" className="h-7 w-7 text-text-accent" />
          </div>
          <span className={`inline-flex rounded-pill border px-5 py-1 text-[11px] font-medium ${badgeTone(health?.ai.status ?? "unknown")}`}>
            {health?.ai.status === "residency_blocked"
              ? "Paused (residency guard active)"
              : health?.ai.status ?? "Checking"}
          </span>
          <p className="text-[11px] text-text-secondary">
            {health?.ai.note ?? "Checking configured region and residency rules."}
          </p>
        </div>

        <div className="rounded-lg border border-border-subtle bg-bg-card p-9 space-y-3">
          <span className="text-xs font-semibold text-text-primary">Customer Messaging Transport</span>
          <span className={`inline-flex rounded-pill border px-5 py-1 text-[11px] font-medium ${badgeTone("persisted_only")}`}>
            Stored locally only
          </span>
          <p className="text-[11px] text-text-secondary">
            {health?.messaging_transport.note ?? "No external WhatsApp or SMS delivery channel connected."}
          </p>
        </div>

        <div className="rounded-lg border border-border-subtle bg-bg-card p-9 space-y-2 text-xs text-text-secondary">
          <span className="block font-semibold text-text-primary">Continuous Issue Sync</span>
          <div>Background poller: {health?.ingestion.poller_enabled ? "Enabled" : "Disabled (manual)"}</div>
          <div>Last status: {health?.ingestion.last_status ?? "—"} · Page checkpoint: {health?.ingestion.last_page_checkpoint ?? 1}</div>
          <div>Last success: {formatIst(health?.ingestion.last_success_at)}</div>
        </div>

        <div className="rounded-lg border border-border-subtle bg-bg-card p-9 space-y-2 text-xs text-text-secondary">
          <span className="block font-semibold text-text-primary">Reminders &amp; Dispatcher</span>
          <div>Dispatcher: {health?.dispatcher.enabled ? "Enabled" : "Disabled (opt-in)"}</div>
          <div>Reminder worker: {health?.reminder_worker.enabled ? "Enabled" : "Disabled (opt-in)"} · Due: {health?.reminder_worker.due_count ?? 0}</div>
          <div>Last reminder sweep: {formatIst(health?.reminder_worker.last_run_at)}</div>
        </div>
      </section>

      <section aria-label="Automated contact kill switches" className="rounded-lg border border-border-default bg-bg-card p-10 space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h2 className="text-base font-semibold text-text-primary">Safety Controls &amp; Kill Switches</h2>
            <p className="mt-1 text-xs text-text-secondary">
              Global pause always overrides workspace settings and persists across restarts.
            </p>
          </div>
          <span className={`inline-flex items-center gap-2 rounded-pill border px-6 py-2 text-xs font-semibold ${
            health?.controls.automated_contact_allowed
              ? "border-mint/60 bg-mint/20 text-text-primary"
              : "border-text-accent/35 bg-text-accent/10 text-text-accent"
          }`}>
            {health?.controls.automated_contact_allowed ? (
              <>
                <CheckCircle2 aria-hidden="true" className="h-6 w-6" />
                <span>Automated contact permitted</span>
              </>
            ) : (
              <>
                <PauseCircle aria-hidden="true" className="h-6 w-6" />
                <span>Automated contact paused</span>
              </>
            )}
          </span>
        </div>

        <div className="flex flex-wrap gap-4">
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              setConfirmAction({
                title: "Pause all automated contact (Global)?",
                detail: "This immediately halts outreach and reminders across every workspace until manually resumed.",
                url: "/api/automation/controls/pause",
                body: { scope: "global", reason: "Paused from Operations Monitor" },
              })
            }
            className="inline-flex min-h-[44px] items-center gap-2 rounded-md border border-border-default bg-bg-card px-8 text-xs font-semibold text-text-primary hover:bg-bg-chip disabled:opacity-60"
          >
            <PauseCircle aria-hidden="true" className="h-6 w-6" />
            <span>Pause global contact</span>
          </button>

          <button
            type="button"
            disabled={busy}
            onClick={() =>
              setConfirmAction({
                title: "Pause workspace automated contact?",
                detail: "Stops activation and scheduled reminders for this workspace only.",
                url: "/api/automation/controls/pause",
                body: { scope: "tenant", reason: "Workspace paused from Operations Monitor" },
              })
            }
            className="inline-flex min-h-[44px] items-center gap-2 rounded-md border border-border-default bg-bg-card px-8 text-xs font-semibold text-text-primary hover:bg-bg-chip disabled:opacity-60"
          >
            <span>Pause workspace</span>
          </button>

          <button
            type="button"
            disabled={busy}
            onClick={() =>
              setConfirmAction({
                title: "Allow workspace automated contact?",
                detail: "Only permits explicit activation runs; importing delivery issues still never sends customer messages.",
                url: "/api/automation/controls/resume",
                body: { scope: "tenant", reason: "Resumed by operator" },
              })
            }
            className="inline-flex min-h-[44px] items-center gap-2 rounded-md bg-text-accent px-8 text-xs font-semibold text-white disabled:opacity-60"
          >
            <PlayCircle aria-hidden="true" className="h-6 w-6" />
            <span>Resume workspace</span>
          </button>
        </div>
      </section>

      <section aria-label="Courier update counts" className="rounded-lg border border-border-subtle bg-bg-card p-10">
        <h2 className="mb-6 text-base font-semibold text-text-primary">Courier Operation Queue</h2>
        <div className="grid grid-cols-2 gap-5 sm:grid-cols-3 lg:grid-cols-6">
          {[
            ["Queued", health?.dispatcher.counts.PENDING ?? 0],
            ["In progress", health?.dispatcher.counts.IN_PROGRESS ?? 0],
            ["Checking", health?.dispatcher.counts.RECONCILING ?? 0],
            ["Confirmed", health?.dispatcher.counts.SUCCEEDED ?? 0],
            ["Failed", health?.dispatcher.counts.FAILED ?? 0],
            ["Needs check", health?.dispatcher.counts.UNKNOWN_PENDING_RECONCILIATION ?? 0],
          ].map(([label, count]) => (
            <div key={String(label)} className="rounded-md border border-border-subtle bg-bg-panel/60 p-7">
              <p className="text-[11px] font-medium text-text-secondary">{label}</p>
              <p className="mt-2 text-xl font-semibold tabular-nums text-text-primary">{count}</p>
            </div>
          ))}
        </div>
      </section>

      <section aria-label="Historical delivery issue backfill" className="rounded-lg border border-border-subtle bg-bg-card p-10 space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h2 className="text-base font-semibold text-text-primary">Historical Issue Backfill</h2>
            <p className="mt-1 text-xs text-text-secondary">
              Imports existing open delivery issues without sending any customer messages.
            </p>
          </div>
          <div className="flex flex-wrap gap-3">
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void executePost(
                  "/api/automation/backfill",
                  { status: "open", per_page: 50 },
                  "Historical backfill job created.",
                )
              }
              className="inline-flex min-h-[44px] items-center rounded-md border border-border-default bg-bg-card px-8 text-xs font-semibold text-text-primary hover:bg-bg-chip disabled:opacity-60"
            >
              Start backfill job
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void executePost(
                  "/api/automation/poll",
                  { max_pages: 5 },
                  "Bounded poll cycle completed.",
                )
              }
              className="inline-flex min-h-[44px] items-center rounded-md border border-border-default bg-bg-page px-8 text-xs font-semibold text-text-primary hover:bg-bg-chip disabled:opacity-60"
            >
              Run one poll cycle
            </button>
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full min-w-[680px] text-left text-xs">
            <thead>
              <tr className="border-b border-border-subtle text-text-secondary">
                <th className="py-4 pr-5 font-semibold">Status</th>
                <th className="py-4 pr-5 font-semibold">Checkpoint</th>
                <th className="py-4 pr-5 font-semibold">Imported</th>
                <th className="py-4 pr-5 font-semibold">Skipped</th>
                <th className="py-4 pr-5 font-semibold">Failed</th>
                <th className="py-4 pr-5 font-semibold">Started</th>
                <th className="py-4 text-right font-semibold">Actions</th>
              </tr>
            </thead>
            <tbody>
              {jobs.length === 0 ? (
                <tr>
                  <td colSpan={7} className="py-10 text-center text-text-secondary">
                    No historical backfill jobs recorded yet.
                  </td>
                </tr>
              ) : (
                jobs.map((job) => (
                  <tr key={job.id} className="border-b border-border-subtle/70">
                    <td className="py-5 pr-5 capitalize text-text-primary">{job.status}</td>
                    <td className="py-5 pr-5 text-text-secondary">Page {job.last_completed_page} (next {job.current_page})</td>
                    <td className="py-5 pr-5 tabular-nums text-text-primary">{job.records_imported}</td>
                    <td className="py-5 pr-5 tabular-nums text-text-secondary">{job.records_skipped}</td>
                    <td className="py-5 pr-5 tabular-nums text-text-secondary">{job.records_failed}</td>
                    <td className="py-5 pr-5 text-text-secondary">{formatIst(job.started_at)}</td>
                    <td className="py-5 text-right">
                      <div className="inline-flex flex-wrap justify-end gap-2">
                        {job.status === "pending" || job.status === "running" ? (
                          <>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() =>
                                void executePost(
                                  `/api/automation/backfill/${job.id}/run`,
                                  { max_pages: 5 },
                                  "Processed backfill batch.",
                                )
                              }
                              className="min-h-[34px] rounded-md border border-border-default bg-bg-card px-5 text-[11px] font-medium"
                            >
                              Run batch
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() =>
                                void executePost(
                                  `/api/automation/backfill/${job.id}/pause`,
                                  {},
                                  "Backfill job paused.",
                                )
                              }
                              className="min-h-[34px] rounded-md border border-border-default bg-bg-page px-5 text-[11px] font-medium"
                            >
                              Pause
                            </button>
                          </>
                        ) : null}
                        {job.status === "paused" || job.status === "failed" ? (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() =>
                              void executePost(
                                `/api/automation/backfill/${job.id}/resume`,
                                {},
                                "Backfill job resumed.",
                              )
                            }
                            className="min-h-[34px] rounded-md bg-text-accent px-5 text-[11px] font-medium text-white"
                          >
                            Resume
                          </button>
                        ) : null}
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>

      {confirmAction ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={confirmAction.title}
          className="fixed inset-0 z-50 flex items-center justify-center bg-text-primary/40 p-8"
        >
          <div className="w-full max-w-[440px] rounded-lg border border-border-default bg-bg-card p-11 shadow-lg space-y-6">
            <h3 className="text-lg font-semibold text-text-primary">{confirmAction.title}</h3>
            <p className="text-sm text-text-secondary">{confirmAction.detail}</p>
            <div className="flex justify-end gap-4">
              <button
                type="button"
                onClick={() => setConfirmAction(null)}
                className="min-h-[44px] rounded-md border border-border-default bg-bg-page px-8 text-xs font-semibold text-text-primary"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() =>
                  void executePost(
                    confirmAction.url,
                    confirmAction.body,
                    "Safety control updated.",
                  )
                }
                className="min-h-[44px] rounded-md bg-text-accent px-8 text-xs font-semibold text-white"
              >
                Confirm
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
