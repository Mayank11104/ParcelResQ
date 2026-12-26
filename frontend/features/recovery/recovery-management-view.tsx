"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  MessageSquareText,
  RefreshCw,
  ShieldAlert,
  UserCheck,
  XCircle,
} from "lucide-react";

interface RecoverySummary {
  total_cases: number;
  awaiting_customer: number;
  customer_accepted: number;
  awaiting_confirmation: number;
  tms_in_progress: number;
  reconciliation_required: number;
  awaiting_operator: number;
  confirmed_recovery: number;
  failed_recovery: number;
}

interface ReconHistoryEntry {
  at?: string;
  prev_status?: string;
  outcome?: string;
  replay_suppressed?: boolean;
}

interface RecoveryCaseRow {
  ndr_case_id: string;
  ndr_id: string;
  awb: string;
  brand: string;
  reason_code: string;
  ndr_status: string;
  delivery_status: string;
  payment_mode: string;
  cod_amount: number;
  opted_out: boolean;
  attempted_at: string;
  customer_display_name: string;
  customer_phone_masked: string;
  conversation_id: string | null;
  conversation_status: string | null;
  workflow_stage: string | null;
  human_takeover: boolean;
  handoff_reason: string | null;
  pending_action_type: string | null;
  pending_action_expires_at: string | null;
  latest_decision: string | null;
  latest_decision_reason: string | null;
  latest_operation_id: string | null;
  latest_operation_type: string | null;
  latest_operation_status: string | null;
  latest_operation_attempts: number;
  latest_operation_error_code: string | null;
  latest_operation_updated_at: string | null;
  reconciliation_history: ReconHistoryEntry[];
}

function humanizeStatus(raw: string | null | undefined): string {
  if (!raw) return "Not started";
  const map: Record<string, string> = {
    SUCCEEDED: "Confirmed",
    FAILED: "Failed",
    PENDING: "Queued",
    IN_PROGRESS: "In progress",
    RECONCILING: "Checking status",
    UNKNOWN_PENDING_RECONCILIATION: "Needs status check",
    CANCELLED: "Cancelled",
    initial: "Opened",
    collecting_details: "Collecting details",
    awaiting_confirmation: "Awaiting confirmation",
    executing: "Submitting request",
    awaiting_reconciliation: "Checking courier status",
    completed_recovery: "Completed",
    escalated: "Needs operator review",
    closed_opt_out: "Opted out",
    closed_polite: "Closed",
  };
  return map[raw] ?? raw.replaceAll("_", " ");
}

function statusPillClass(raw: string | null | undefined): string {
  if (raw === "SUCCEEDED" || raw === "completed_recovery") {
    return "border-mint/50 bg-mint/20 text-text-primary";
  }
  if (raw === "FAILED" || raw === "closed_opt_out") {
    return "border-border-default bg-bg-chip text-text-primary";
  }
  if (raw === "UNKNOWN_PENDING_RECONCILIATION" || raw === "escalated" || raw === "awaiting_reconciliation") {
    return "border-text-accent/35 bg-text-accent/10 text-text-accent";
  }
  return "border-border-subtle bg-bg-panel text-text-secondary";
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

export function RecoveryManagementView() {
  const [summary, setSummary] = useState<RecoverySummary | null>(null);
  const [cases, setCases] = useState<RecoveryCaseRow[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(0);
  const [awbFilter, setAwbFilter] = useState("");
  const [stageFilter, setStageFilter] = useState("");
  const [opStatusFilter, setOpStatusFilter] = useState("");
  const [selected, setSelected] = useState<RecoveryCaseRow | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [toast, setToast] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    const qs = new URLSearchParams({ page: String(page), per_page: "20" });
    if (awbFilter.trim()) qs.set("awb", awbFilter.trim());
    if (stageFilter) qs.set("stage", stageFilter);
    if (opStatusFilter) qs.set("operation_status", opStatusFilter);

    try {
      const [sumRes, caseRes] = await Promise.all([
        fetch("/api/recovery/summary", { cache: "no-store" }),
        fetch(`/api/recovery/cases?${qs.toString()}`, { cache: "no-store" }),
      ]);
      if (!sumRes.ok || !caseRes.ok) {
        const failed = !sumRes.ok ? sumRes : caseRes;
        const body = (await failed.json().catch(() => ({}))) as { error?: string };
        throw new Error(body.error || "Unable to load recovery cases right now.");
      }
      const sumData = (await sumRes.json()) as RecoverySummary;
      const caseData = (await caseRes.json()) as {
        items: RecoveryCaseRow[];
        total: number;
        total_pages: number;
      };
      setSummary(sumData);
      setCases(caseData.items);
      setTotal(caseData.total);
      setTotalPages(caseData.total_pages);
      setSelected((prev) =>
        prev ? caseData.items.find((i) => i.ndr_case_id === prev.ndr_case_id) ?? null : null,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load recovery data.");
    } finally {
      setLoading(false);
    }
  }, [page, awbFilter, stageFilter, opStatusFilter]);

  useEffect(() => {
    let cancelled = false;
    const qs = new URLSearchParams({ page: String(page), per_page: "20" });
    if (awbFilter.trim()) qs.set("awb", awbFilter.trim());
    if (stageFilter) qs.set("stage", stageFilter);
    if (opStatusFilter) qs.set("operation_status", opStatusFilter);

    void Promise.all([
      fetch("/api/recovery/summary", { cache: "no-store" }),
      fetch(`/api/recovery/cases?${qs.toString()}`, { cache: "no-store" }),
    ])
      .then(async ([sumRes, caseRes]) => {
        if (!sumRes.ok || !caseRes.ok) {
          const failed = !sumRes.ok ? sumRes : caseRes;
          const body = (await failed.json().catch(() => ({}))) as { error?: string };
          throw new Error(body.error || "Unable to load recovery cases right now.");
        }
        return [
          (await sumRes.json()) as RecoverySummary,
          (await caseRes.json()) as {
            items: RecoveryCaseRow[];
            total: number;
            total_pages: number;
          },
        ] as const;
      })
      .then(([sumData, caseData]) => {
        if (!cancelled) {
          setSummary(sumData);
          setCases(caseData.items);
          setTotal(caseData.total);
          setTotalPages(caseData.total_pages);
          setError(null);
          setSelected((prev) =>
            prev ? caseData.items.find((i) => i.ndr_case_id === prev.ndr_case_id) ?? null : null,
          );
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Unable to load recovery data.");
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
  }, [page, awbFilter, stageFilter, opStatusFilter]);

  async function runAction(
    key: string,
    url: string,
    successMessage: string,
    body?: Record<string, unknown>,
  ) {
    setBusyId(key);
    setToast(null);
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: body ? { "Content-Type": "application/json" } : undefined,
        body: body ? JSON.stringify(body) : undefined,
      });
      const data = (await res.json().catch(() => ({}))) as { error?: string };
      if (!res.ok) {
        throw new Error(data.error || "Action could not be completed.");
      }
      setToast({ kind: "ok", text: successMessage });
      await loadData();
    } catch (err) {
      setToast({
        kind: "err",
        text: err instanceof Error ? err.message : "Action failed.",
      });
    } finally {
      setBusyId(null);
    }
  }

  const metricCards: Array<{ label: string; value: number | undefined }> = [
    { label: "Total cases", value: summary?.total_cases },
    { label: "Awaiting customer", value: summary?.awaiting_customer },
    { label: "Accepted by customer", value: summary?.customer_accepted },
    { label: "Awaiting confirmation", value: summary?.awaiting_confirmation },
    { label: "Courier update active", value: summary?.tms_in_progress },
    { label: "Needs status check", value: summary?.reconciliation_required },
    { label: "Needs operator review", value: summary?.awaiting_operator },
    { label: "Confirmed recovery", value: summary?.confirmed_recovery },
    { label: "Failed recovery", value: summary?.failed_recovery },
  ];

  return (
    <div className="space-y-11">
      <div className="flex flex-wrap items-start justify-between gap-6">
        <div className="min-w-0">
          <h1 className="text-xl font-semibold text-text-primary">Recovery Management</h1>
          <p className="mt-2 max-w-[68ch] text-sm text-text-secondary">
            Review failed delivery recovery cases, monitor courier update states, and perform safe operator actions backed by server verification.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadData()}
          disabled={loading}
          className="inline-flex min-h-[44px] items-center gap-3 rounded-md border border-border-default bg-bg-card px-9 text-xs font-semibold text-text-primary hover:bg-bg-chip disabled:opacity-60"
        >
          <RefreshCw aria-hidden="true" className="h-7 w-7" />
          <span>Refresh</span>
        </button>
      </div>

      {toast ? (
        <div
          role={toast.kind === "err" ? "alert" : "status"}
          className={`flex items-center gap-4 rounded-md border px-8 py-5 text-xs ${
            toast.kind === "ok"
              ? "border-mint/60 bg-mint/15 text-text-primary"
              : "border-text-accent/40 bg-bg-card text-text-accent"
          }`}
        >
          {toast.kind === "ok" ? (
            <CheckCircle2 aria-hidden="true" className="h-7 w-7 shrink-0" />
          ) : (
            <AlertCircle aria-hidden="true" className="h-7 w-7 shrink-0" />
          )}
          <span>{toast.text}</span>
        </div>
      ) : null}

      {error ? (
        <div
          role="alert"
          className="rounded-lg border border-border-default bg-bg-card p-10 text-sm text-text-secondary"
        >
          {error}
        </div>
      ) : null}

      <section aria-label="Recovery lifecycle summary" className="grid grid-cols-2 gap-6 sm:grid-cols-3 lg:grid-cols-5">
        {metricCards.map((card) => (
          <div
            key={card.label}
            className="rounded-lg border border-border-subtle bg-bg-card p-8"
          >
            <p className="text-xs font-medium text-text-secondary">{card.label}</p>
            <p className="mt-3 text-2xl font-semibold tabular-nums text-text-primary">
              {loading && !summary ? "—" : (card.value ?? "—")}
            </p>
          </div>
        ))}
      </section>

      <section className="rounded-lg border border-border-subtle bg-bg-card p-9">
        <div className="mb-8 flex flex-wrap items-end gap-5">
          <div className="min-w-[180px] flex-1">
            <label htmlFor="rec-awb" className="mb-2 block text-xs font-medium text-text-secondary">
              Search by AWB Number
            </label>
            <input
              id="rec-awb"
              type="text"
              value={awbFilter}
              onChange={(e) => {
                setPage(1);
                setAwbFilter(e.target.value);
              }}
              placeholder="Exact AWB number"
              className="min-h-[44px] w-full rounded-md border border-border-default bg-bg-page px-7 text-sm text-text-primary"
            />
          </div>
          <div className="min-w-[180px]">
            <label htmlFor="rec-stage" className="mb-2 block text-xs font-medium text-text-secondary">
              Conversation Stage
            </label>
            <select
              id="rec-stage"
              value={stageFilter}
              onChange={(e) => {
                setPage(1);
                setStageFilter(e.target.value);
              }}
              className="min-h-[44px] w-full rounded-md border border-border-default bg-bg-page px-7 text-sm text-text-primary"
            >
              <option value="">All stages</option>
              <option value="awaiting_confirmation">Awaiting confirmation</option>
              <option value="escalated">Needs operator review</option>
              <option value="awaiting_reconciliation">Checking courier status</option>
              <option value="completed_recovery">Completed</option>
              <option value="closed_opt_out">Opted out</option>
            </select>
          </div>
          <div className="min-w-[180px]">
            <label htmlFor="rec-op-status" className="mb-2 block text-xs font-medium text-text-secondary">
              Courier Update State
            </label>
            <select
              id="rec-op-status"
              value={opStatusFilter}
              onChange={(e) => {
                setPage(1);
                setOpStatusFilter(e.target.value);
              }}
              className="min-h-[44px] w-full rounded-md border border-border-default bg-bg-page px-7 text-sm text-text-primary"
            >
              <option value="">All states</option>
              <option value="PENDING">Queued</option>
              <option value="IN_PROGRESS">In progress</option>
              <option value="UNKNOWN_PENDING_RECONCILIATION">Needs status check</option>
              <option value="SUCCEEDED">Confirmed</option>
              <option value="FAILED">Failed</option>
            </select>
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full min-w-[760px] text-left text-xs">
            <thead>
              <tr className="border-b border-border-subtle text-text-secondary">
                <th className="py-5 pr-5 font-semibold">AWB</th>
                <th className="py-5 pr-5 font-semibold">Customer</th>
                <th className="py-5 pr-5 font-semibold">Reason</th>
                <th className="py-5 pr-5 font-semibold">Workflow</th>
                <th className="py-5 pr-5 font-semibold">Courier Update</th>
                <th className="py-5 pr-5 font-semibold">Updated</th>
                <th className="py-5 font-semibold text-right">Details</th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr>
                  <td colSpan={7} className="py-12 text-center text-text-secondary">
                    Loading recovery cases…
                  </td>
                </tr>
              ) : cases.length === 0 ? (
                <tr>
                  <td colSpan={7} className="py-12 text-center text-text-secondary">
                    No recovery cases match the current filters.
                  </td>
                </tr>
              ) : (
                cases.map((row) => (
                  <tr
                    key={row.ndr_case_id}
                    className={`border-b border-border-subtle/70 ${
                      selected?.ndr_case_id === row.ndr_case_id ? "bg-bg-panel/80" : ""
                    }`}
                  >
                    <td className="py-6 pr-5 font-mono text-text-primary">{row.awb}</td>
                    <td className="py-6 pr-5 text-text-primary">
                      <div>{row.customer_display_name}</div>
                      <div className="text-[11px] text-text-tertiary">{row.customer_phone_masked}</div>
                    </td>
                    <td className="py-6 pr-5 text-text-secondary">
                      {row.reason_code.replaceAll("_", " ")}
                    </td>
                    <td className="py-6 pr-5">
                      <span
                        className={`inline-flex rounded-pill border px-5 py-1 text-[11px] font-medium ${statusPillClass(
                          row.opted_out ? "closed_opt_out" : row.workflow_stage,
                        )}`}
                      >
                        {row.opted_out
                          ? "Opted out"
                          : row.human_takeover
                            ? "Operator handling"
                            : humanizeStatus(row.workflow_stage)}
                      </span>
                    </td>
                    <td className="py-6 pr-5">
                      <span
                        className={`inline-flex rounded-pill border px-5 py-1 text-[11px] font-medium ${statusPillClass(
                          row.latest_operation_status,
                        )}`}
                      >
                        {humanizeStatus(row.latest_operation_status)}
                      </span>
                    </td>
                    <td className="py-6 pr-5 text-text-secondary">
                      {formatIst(row.latest_operation_updated_at ?? row.attempted_at)}
                    </td>
                    <td className="py-6 text-right">
                      <button
                        type="button"
                        onClick={() => setSelected(row)}
                        className="inline-flex min-h-[36px] items-center rounded-md border border-border-default bg-bg-card px-6 text-[11px] font-semibold text-text-primary hover:bg-bg-chip"
                      >
                        Inspect
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        <div className="mt-8 flex items-center justify-between text-xs text-text-secondary">
          <span>
            Showing {cases.length} of {total} cases
          </span>
          <div className="flex items-center gap-4">
            <button
              type="button"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              className="min-h-[36px] rounded-md border border-border-default bg-bg-card px-6 disabled:opacity-50"
            >
              Previous
            </button>
            <span>
              Page {page} of {Math.max(1, totalPages)}
            </span>
            <button
              type="button"
              disabled={page >= totalPages}
              onClick={() => setPage((p) => p + 1)}
              className="min-h-[36px] rounded-md border border-border-default bg-bg-card px-6 disabled:opacity-50"
            >
              Next
            </button>
          </div>
        </div>
      </section>

      {selected ? (
        <section
          aria-label="Selected recovery case details"
          className="rounded-lg border border-border-default bg-bg-card p-10 space-y-8"
        >
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div>
              <h2 className="text-lg font-semibold text-text-primary">
                Case {selected.awb}
              </h2>
              <p className="mt-1 text-xs text-text-secondary">
                {selected.brand} · {selected.payment_mode} (₹{selected.cod_amount}) · Shipment status: {selected.delivery_status}
              </p>
            </div>
            <div className="flex flex-wrap gap-3">
              <Link
                href={`/ndr/${selected.ndr_case_id}`}
                className="inline-flex min-h-[40px] items-center rounded-md border border-border-default bg-bg-page px-7 text-xs font-medium text-text-primary hover:bg-bg-chip"
              >
                Open Delivery Issue
              </Link>
              {selected.conversation_id ? (
                <Link
                  href={`/conversations/${selected.conversation_id}`}
                  className="inline-flex min-h-[40px] items-center gap-2 rounded-md border border-border-default bg-bg-page px-7 text-xs font-medium text-text-primary hover:bg-bg-chip"
                >
                  <MessageSquareText aria-hidden="true" className="h-6 w-6" />
                  <span>Open Conversation</span>
                </Link>
              ) : null}
            </div>
          </div>

          <div className="grid grid-cols-1 gap-6 md:grid-cols-3 text-xs">
            <div className="rounded-md border border-border-subtle bg-bg-panel/60 p-7">
              <p className="font-semibold text-text-primary">Recovery Context</p>
              <dl className="mt-3 space-y-2 text-text-secondary">
                <div>Reason: {selected.reason_code.replaceAll("_", " ")}</div>
                <div>Opt-out: {selected.opted_out ? "Yes (suppressed)" : "No"}</div>
                <div>Pending action: {selected.pending_action_type ?? "None"}</div>
                <div>Handoff reason: {selected.handoff_reason ?? "—"}</div>
              </dl>
            </div>
            <div className="rounded-md border border-border-subtle bg-bg-panel/60 p-7">
              <p className="font-semibold text-text-primary">Courier Operation</p>
              <dl className="mt-3 space-y-2 text-text-secondary">
                <div>Action: {selected.latest_operation_type ?? "None"}</div>
                <div>State: {humanizeStatus(selected.latest_operation_status)}</div>
                <div>Attempts: {selected.latest_operation_attempts}</div>
                <div>Last error: {selected.latest_operation_error_code ?? "None"}</div>
              </dl>
            </div>
            <div className="rounded-md border border-border-subtle bg-bg-panel/60 p-7">
              <p className="font-semibold text-text-primary">Status Check History</p>
              {selected.reconciliation_history.length === 0 ? (
                <p className="mt-3 text-text-tertiary">No status checks recorded yet.</p>
              ) : (
                <ul className="mt-3 space-y-2 text-text-secondary">
                  {selected.reconciliation_history.slice(-4).map((h, i) => (
                    <li key={i}>
                      {h.outcome ?? "Checked"} · {formatIst(h.at)}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>

          <div className="flex flex-wrap gap-4 border-t border-border-subtle pt-7">
            {selected.conversation_id && !selected.human_takeover && selected.conversation_status !== "resolved" ? (
              <button
                type="button"
                disabled={busyId !== null}
                onClick={() =>
                  void runAction(
                    `takeover-${selected.conversation_id}`,
                    `/api/conversations/${selected.conversation_id}/takeover`,
                    "Conversation moved to operator handling.",
                  )
                }
                className="inline-flex min-h-[44px] items-center gap-2 rounded-md border border-border-default bg-bg-card px-8 text-xs font-semibold text-text-primary hover:bg-bg-chip disabled:opacity-60"
              >
                <UserCheck aria-hidden="true" className="h-6 w-6" />
                <span>Take over conversation</span>
              </button>
            ) : null}

            {selected.conversation_id && selected.pending_action_type ? (
              <button
                type="button"
                disabled={busyId !== null}
                onClick={() =>
                  void runAction(
                    `cancel-${selected.conversation_id}`,
                    `/api/conversations/${selected.conversation_id}/cancel-pending`,
                    "Pending customer confirmation cancelled.",
                  )
                }
                className="inline-flex min-h-[44px] items-center gap-2 rounded-md border border-border-default bg-bg-card px-8 text-xs font-semibold text-text-primary hover:bg-bg-chip disabled:opacity-60"
              >
                <XCircle aria-hidden="true" className="h-6 w-6" />
                <span>Cancel pending action</span>
              </button>
            ) : null}

            {selected.conversation_id && selected.conversation_status !== "resolved" ? (
              <button
                type="button"
                disabled={busyId !== null}
                onClick={() =>
                  void runAction(
                    `resolve-${selected.conversation_id}`,
                    `/api/conversations/${selected.conversation_id}/resolve`,
                    "Conversation marked resolved.",
                  )
                }
                className="inline-flex min-h-[44px] items-center gap-2 rounded-md border border-border-default bg-bg-card px-8 text-xs font-semibold text-text-primary hover:bg-bg-chip disabled:opacity-60"
              >
                <CheckCircle2 aria-hidden="true" className="h-6 w-6" />
                <span>Resolve conversation</span>
              </button>
            ) : null}

            {selected.latest_operation_id &&
            (selected.latest_operation_status === "UNKNOWN_PENDING_RECONCILIATION" ||
              selected.latest_operation_status === "IN_PROGRESS") ? (
              <button
                type="button"
                disabled={busyId !== null}
                onClick={() =>
                  void runAction(
                    `reconcile-${selected.latest_operation_id}`,
                    `/api/recovery/operations/${selected.latest_operation_id}/reconcile`,
                    "Courier status check completed.",
                  )
                }
                className="inline-flex min-h-[44px] items-center gap-2 rounded-md bg-text-accent px-8 text-xs font-semibold text-white disabled:opacity-60"
              >
                <ShieldAlert aria-hidden="true" className="h-6 w-6" />
                <span>Verify courier status</span>
              </button>
            ) : null}
          </div>
        </section>
      ) : null}
    </div>
  );
}
