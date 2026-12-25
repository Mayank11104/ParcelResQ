import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import { Activity } from "lucide-react";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import {
  DashboardApiError,
  fetchBackendHealth,
  fetchDashboardSummary,
} from "@/features/dashboard/api";
import { KpiCard } from "@/features/dashboard/kpi-card";
import { NdrReasonChart } from "@/features/dashboard/ndr-reason-chart";
import {
  resolveKpiStatus,
  resolvePanelStatus,
} from "@/features/dashboard/overview-dashboard";
import { RecentNdrTable } from "@/features/dashboard/recent-ndr-table";
import { RecentOperationsTable } from "@/features/dashboard/recent-operations-table";
import { RecoveryStatusChart } from "@/features/dashboard/recovery-status-chart";
import {
  type DashboardSummary,
  isValidDashboardSummary,
} from "@/features/dashboard/types";
import {
  handleBackendHealthProxy,
  handleDashboardSummaryProxy,
} from "@/lib/backend-proxy";

const ORIGINAL_ENV = {
  PARCELRESQ_BACKEND_URL: process.env.PARCELRESQ_BACKEND_URL,
  OPS_API_KEY: process.env.OPS_API_KEY,
  DELLIVERY_TMS_API_KEY: process.env.DELLIVERY_TMS_API_KEY,
};
const ORIGINAL_FETCH = globalThis.fetch;

const SAMPLE_NON_ZERO_SUMMARY: DashboardSummary = {
  generated_at: "2026-12-25T05:30:00Z",
  ndr_summary: {
    total_cases: 12,
    open_cases: 5,
    active_recovery_cases: 4,
    terminal_cases: 3,
  },
  ndr_by_status: [
    { ndr_status: "open", count: 5 },
    { ndr_status: "reattempt_scheduled", count: 4 },
    { ndr_status: "closed", count: 3 },
  ],
  ndr_by_reason: [
    { reason_code: "CUSTOMER_NOT_REACHABLE", count: 7 },
    { reason_code: "ADDRESS_ISSUE", count: 5 },
  ],
  recovery_summary: {
    total_operations: 6,
    succeeded_operations: 3,
    failed_operations: 1,
    unknown_pending_reconciliation_operations: 1,
    in_progress_operations: 1,
    pending_operations: 0,
    reconciling_operations: 0,
    cancelled_operations: 0,
  },
  recovery_by_status: [
    { status: "SUCCEEDED", count: 3 },
    { status: "FAILED", count: 1 },
    { status: "UNKNOWN_PENDING_RECONCILIATION", count: 1 },
    { status: "IN_PROGRESS", count: 1 },
    { status: "RECONCILING", count: 0 },
    { status: "PENDING", count: 0 },
    { status: "CANCELLED", count: 0 },
  ],
  recovery_by_type: [
    {
      operation_type: "reattempt",
      total: 4,
      succeeded: 2,
      failed: 1,
      unknown_pending_reconciliation: 0,
      in_progress: 1,
      pending: 0,
      reconciling: 0,
      cancelled: 0,
    },
    {
      operation_type: "payment_mode",
      total: 2,
      succeeded: 1,
      failed: 0,
      unknown_pending_reconciliation: 1,
      in_progress: 0,
      pending: 0,
      reconciling: 0,
      cancelled: 0,
    },
  ],
  recent_ndrs: [
    {
      id: "11111111-1111-1111-1111-111111111111",
      ndr_id: "NDR-101",
      awb: "DLV100001",
      reason_code: "CUSTOMER_NOT_REACHABLE",
      ndr_status: "open",
      preferred_language: "hi",
      attempt_no: 2,
      attempted_at: "2026-12-25T05:10:00Z",
      updated_at: "2026-12-25T05:12:00Z",
    },
  ],
  recent_operations: [
    {
      id: "22222222-2222-2222-2222-222222222222",
      awb: "DLV100001",
      operation_type: "reattempt",
      status: "SUCCEEDED",
      attempt_count: 1,
      reconciliation_outcome: "tms_confirmed",
      updated_at: "2026-12-25T05:15:00Z",
      created_at: "2026-12-25T05:14:00Z",
    },
  ],
};

const SAMPLE_EMPTY_SUMMARY: DashboardSummary = {
  generated_at: "2026-12-25T05:30:00Z",
  ndr_summary: {
    total_cases: 0,
    open_cases: 0,
    active_recovery_cases: 0,
    terminal_cases: 0,
  },
  ndr_by_status: [],
  ndr_by_reason: [],
  recovery_summary: {
    total_operations: 0,
    succeeded_operations: 0,
    failed_operations: 0,
    unknown_pending_reconciliation_operations: 0,
    in_progress_operations: 0,
    pending_operations: 0,
    reconciling_operations: 0,
    cancelled_operations: 0,
  },
  recovery_by_status: [
    { status: "SUCCEEDED", count: 0 },
    { status: "FAILED", count: 0 },
    { status: "UNKNOWN_PENDING_RECONCILIATION", count: 0 },
    { status: "IN_PROGRESS", count: 0 },
    { status: "RECONCILING", count: 0 },
    { status: "PENDING", count: 0 },
    { status: "CANCELLED", count: 0 },
  ],
  recovery_by_type: [],
  recent_ndrs: [],
  recent_operations: [],
};

function restoreEnvAndFetch() {
  for (const [key, val] of Object.entries(ORIGINAL_ENV)) {
    if (val === undefined) {
      delete process.env[key];
    } else {
      process.env[key] = val;
    }
  }
  globalThis.fetch = ORIGINAL_FETCH;
}

afterEach(() => {
  restoreEnvAndFetch();
});

describe("BFF Dashboard Proxy Routes (8 scenarios + liveness)", () => {
  it("1. forwards server OPS_API_KEY and returns validated non-zero metrics", async () => {
    process.env.PARCELRESQ_BACKEND_URL = "http://127.0.0.1:8000";
    process.env.OPS_API_KEY = "test_server_ops_secret";
    process.env.DELLIVERY_TMS_API_KEY = "test_server_tms_secret";

    let capturedOpsKey: string | null = null;
    let capturedTmsKey: string | null = null;
    const mockFetch: typeof fetch = async (_url, init) => {
      const hdrs = new Headers(init?.headers);
      capturedOpsKey = hdrs.get("X-Ops-API-Key");
      capturedTmsKey = hdrs.get("X-TMS-API-Key");
      return new Response(JSON.stringify(SAMPLE_NON_ZERO_SUMMARY), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    };

    const req = new Request("http://localhost:3000/api/dashboard/summary");
    const resp = await handleDashboardSummaryProxy(req, { fetchFn: mockFetch });
    const body = (await resp.json()) as DashboardSummary;

    assert.equal(resp.status, 200);
    assert.match(resp.headers.get("Cache-Control") ?? "", /no-store/);
    assert.equal(capturedOpsKey, "test_server_ops_secret");
    assert.equal(capturedTmsKey, "test_server_tms_secret");
    assert.equal(body.ndr_summary.total_cases, 12);
    assert.equal(body.recovery_summary.unknown_pending_reconciliation_operations, 1);
    assert.equal(JSON.stringify(body).includes("test_server_ops_secret"), false);
    assert.equal(JSON.stringify(body).includes("test_server_tms_secret"), false);
  });

  it("2. returns genuinely empty summary strictly on HTTP 200", async () => {
    process.env.PARCELRESQ_BACKEND_URL = "http://127.0.0.1:8000";
    process.env.OPS_API_KEY = "test_server_ops_secret";

    const mockFetch: typeof fetch = async () =>
      new Response(JSON.stringify(SAMPLE_EMPTY_SUMMARY), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });

    const req = new Request("http://localhost:3000/api/dashboard/summary");
    const resp = await handleDashboardSummaryProxy(req, { fetchFn: mockFetch });
    const body = (await resp.json()) as DashboardSummary;

    assert.equal(resp.status, 200);
    assert.equal(body.ndr_summary.total_cases, 0);
    assert.deepEqual(body.ndr_by_reason, []);
    assert.equal(body.recovery_summary.total_operations, 0);
  });

  it("3. handles 401 unauthorized distinctly without returning zero metrics", async () => {
    process.env.OPS_API_KEY = "bad_key";

    const mockFetch: typeof fetch = async () =>
      new Response(JSON.stringify({ detail: "Unauthorized" }), { status: 401 });

    const req = new Request("http://localhost:3000/api/dashboard/summary");
    const resp = await handleDashboardSummaryProxy(req, { fetchFn: mockFetch });
    const body = (await resp.json()) as Record<string, unknown>;

    assert.equal(resp.status, 401);
    assert.equal(body.code, "BACKEND_UNAUTHORIZED");
    assert.equal("ndr_summary" in body, false);
  });

  it("4. handles 403 forbidden distinctly from 401", async () => {
    process.env.OPS_API_KEY = "limited_key";

    const mockFetch: typeof fetch = async () =>
      new Response(JSON.stringify({ detail: "Forbidden" }), { status: 403 });

    const req = new Request("http://localhost:3000/api/dashboard/summary");
    const resp = await handleDashboardSummaryProxy(req, { fetchFn: mockFetch });
    const body = (await resp.json()) as Record<string, unknown>;

    assert.equal(resp.status, 403);
    assert.equal(body.code, "BACKEND_FORBIDDEN");
    assert.equal("ndr_summary" in body, false);
  });

  it("5. handles 429 rate limit and preserves Retry-After", async () => {
    process.env.OPS_API_KEY = "test_server_ops_secret";

    const mockFetch: typeof fetch = async () =>
      new Response(JSON.stringify({ detail: "Too many requests" }), {
        status: 429,
        headers: { "Retry-After": "45" },
      });

    const req = new Request("http://localhost:3000/api/dashboard/summary");
    const resp = await handleDashboardSummaryProxy(req, { fetchFn: mockFetch });
    const body = (await resp.json()) as Record<string, unknown>;

    assert.equal(resp.status, 429);
    assert.equal(resp.headers.get("Retry-After"), "45");
    assert.equal(body.code, "BACKEND_RATE_LIMITED");
    assert.equal(body.retryAfterSeconds, 45);
  });

  it("6. handles 500 backend error and missing OPS_API_KEY 503 cleanly", async () => {
    delete process.env.OPS_API_KEY;
    let called = false;
    const req = new Request("http://localhost:3000/api/dashboard/summary");
    const missingResp = await handleDashboardSummaryProxy(req, {
      fetchFn: async () => {
        called = true;
        return new Response("ok", { status: 200 });
      },
    });
    const missingBody = (await missingResp.json()) as Record<string, unknown>;
    assert.equal(called, false);
    assert.equal(missingResp.status, 503);
    assert.equal(missingBody.code, "OPS_CONFIG_MISSING");

    process.env.OPS_API_KEY = "test_server_ops_secret";
    const errResp = await handleDashboardSummaryProxy(req, {
      fetchFn: async () => new Response("Internal error", { status: 500 }),
    });
    const errBody = (await errResp.json()) as Record<string, unknown>;
    assert.equal(errResp.status, 500);
    assert.equal(errBody.code, "BACKEND_SERVER_ERROR");
  });

  it("7. maps network timeout to 504 BACKEND_TIMEOUT", async () => {
    process.env.OPS_API_KEY = "test_server_ops_secret";

    const mockFetch: typeof fetch = async () => {
      throw new DOMException("Timed out", "TimeoutError");
    };

    const req = new Request("http://localhost:3000/api/dashboard/summary");
    const resp = await handleDashboardSummaryProxy(req, { fetchFn: mockFetch });
    const body = (await resp.json()) as Record<string, unknown>;

    assert.equal(resp.status, 504);
    assert.equal(body.code, "BACKEND_TIMEOUT");
  });

  it("8. rejects malformed JSON or incomplete schema with 502", async () => {
    process.env.OPS_API_KEY = "test_server_ops_secret";
    const req = new Request("http://localhost:3000/api/dashboard/summary");

    const nonJsonResp = await handleDashboardSummaryProxy(req, {
      fetchFn: async () => new Response("<html>bad gateway</html>", { status: 200 }),
    });
    assert.equal(nonJsonResp.status, 502);
    assert.equal(
      ((await nonJsonResp.json()) as Record<string, unknown>).code,
      "INVALID_UPSTREAM_PAYLOAD",
    );

    const incomplete = {
      ...SAMPLE_NON_ZERO_SUMMARY,
      recent_ndrs: [{ id: "only-id-missing-awb" }],
    };
    const schemaResp = await handleDashboardSummaryProxy(req, {
      fetchFn: async () =>
        new Response(JSON.stringify(incomplete), { status: 200 }),
    });
    assert.equal(schemaResp.status, 502);
    assert.equal(
      ((await schemaResp.json()) as Record<string, unknown>).code,
      "INVALID_UPSTREAM_SCHEMA",
    );
  });

  it("labels system status in business terms without endpoint jargon", async () => {
    const resp = await handleBackendHealthProxy({
      fetchFn: async () =>
        new Response(JSON.stringify({ status: "ok" }), { status: 200 }),
    });
    const body = (await resp.json()) as { ok: boolean; detail: string };
    assert.equal(resp.status, 200);
    assert.equal(body.ok, true);
    assert.match(body.detail, /responding/i);
    assert.doesNotMatch(body.detail, /FastAPI|GET \/api|metrics auth/i);
  });
});

describe("Client API Fetcher & Validation", () => {
  it("handles 401, 403, 429, 500, timeout, malformed payload, empty 200, and data 200", async () => {
    globalThis.fetch = async () =>
      new Response(JSON.stringify(SAMPLE_NON_ZERO_SUMMARY), { status: 200 });
    const loaded = await fetchDashboardSummary();
    assert.equal(loaded.ndr_summary.total_cases, 12);

    globalThis.fetch = async () =>
      new Response(JSON.stringify(SAMPLE_EMPTY_SUMMARY), { status: 200 });
    const empty = await fetchDashboardSummary();
    assert.equal(empty.ndr_summary.total_cases, 0);

    globalThis.fetch = async () =>
      new Response(
        JSON.stringify({
          error: "Authentication failed (HTTP 401).",
          code: "BACKEND_UNAUTHORIZED",
          statusCode: 401,
        }),
        { status: 401 },
      );
    await assert.rejects(fetchDashboardSummary(), (err: unknown) => {
      assert.ok(err instanceof DashboardApiError);
      assert.equal(err.statusCode, 401);
      assert.equal(err.code, "BACKEND_UNAUTHORIZED");
      return true;
    });

    globalThis.fetch = async () => new Response("{}", { status: 403 });
    await assert.rejects(fetchDashboardSummary(), (err: unknown) => {
      assert.ok(err instanceof DashboardApiError);
      assert.equal(err.statusCode, 403);
      assert.equal(err.code, "BACKEND_FORBIDDEN");
      return true;
    });

    globalThis.fetch = async () =>
      new Response("{}", { status: 429, headers: { "Retry-After": "12" } });
    await assert.rejects(fetchDashboardSummary(), (err: unknown) => {
      assert.ok(err instanceof DashboardApiError);
      assert.equal(err.statusCode, 429);
      assert.equal(err.retryAfterSeconds, 12);
      return true;
    });

    globalThis.fetch = async () => new Response("{}", { status: 500 });
    await assert.rejects(fetchDashboardSummary(), (err: unknown) => {
      assert.ok(err instanceof DashboardApiError);
      assert.equal(err.statusCode, 500);
      assert.equal(err.code, "BACKEND_SERVER_ERROR");
      return true;
    });

    globalThis.fetch = async () => {
      throw new TypeError("Failed to fetch");
    };
    await assert.rejects(fetchDashboardSummary(), (err: unknown) => {
      assert.ok(err instanceof DashboardApiError);
      assert.equal(err.code, "NETWORK_ERROR");
      return true;
    });

    globalThis.fetch = async () =>
      new Response(JSON.stringify({ generated_at: "2026-12-25", ndr_summary: {} }), {
        status: 200,
      });
    await assert.rejects(fetchDashboardSummary(), (err: unknown) => {
      assert.ok(err instanceof DashboardApiError);
      assert.equal(err.code, "INVALID_PAYLOAD");
      return true;
    });

    globalThis.fetch = async () => new Response("bad", { status: 503 });
    const healthDegraded = await fetchBackendHealth();
    assert.equal(healthDegraded.ok, false);
    assert.equal(healthDegraded.status, "degraded");

    globalThis.fetch = async () => {
      throw new TypeError("Failed to fetch");
    };
    const healthOffline = await fetchBackendHealth();
    assert.equal(healthOffline.ok, false);
    assert.equal(healthOffline.status, "unavailable");
  });

  it("rejects malformed summary objects in runtime type guard", () => {
    assert.equal(isValidDashboardSummary(SAMPLE_NON_ZERO_SUMMARY), true);
    assert.equal(isValidDashboardSummary(SAMPLE_EMPTY_SUMMARY), true);
    assert.equal(isValidDashboardSummary(null), false);
    assert.equal(
      isValidDashboardSummary({
        ...SAMPLE_NON_ZERO_SUMMARY,
        ndr_by_reason: [{ reason_code: "OPEN", count: -1 }],
      }),
      false,
    );
  });
});

describe("Four-State Component Consistency (Loading / Data / Empty / Unavailable)", () => {
  it("resolves status cleanly across loading, error, empty, and ready", () => {
    assert.equal(
      resolveKpiStatus({ isLoading: true, summary: null }),
      "loading",
    );
    assert.equal(
      resolveKpiStatus({ isLoading: false, summary: null }),
      "unavailable",
    );
    assert.equal(
      resolveKpiStatus({ isLoading: false, summary: SAMPLE_EMPTY_SUMMARY }),
      "ready",
    );

    assert.equal(
      resolvePanelStatus({
        isLoading: true,
        summary: null,
        error: null,
        hasData: false,
      }),
      "loading",
    );
    assert.equal(
      resolvePanelStatus({
        isLoading: false,
        summary: null,
        error: { title: "Error", message: "401", code: "BACKEND_UNAUTHORIZED" },
        hasData: false,
      }),
      "unavailable",
    );
    assert.equal(
      resolvePanelStatus({
        isLoading: false,
        summary: SAMPLE_EMPTY_SUMMARY,
        error: null,
        hasData: false,
      }),
      "empty",
    );
    assert.equal(
      resolvePanelStatus({
        isLoading: false,
        summary: SAMPLE_NON_ZERO_SUMMARY,
        error: null,
        hasData: true,
      }),
      "ready",
    );
  });

  it("renders unavailable state consistently across all cards, charts, and tables with zero false 0s", () => {
    const kpiHtml = renderToStaticMarkup(
      <KpiCard
        label="Failed Delivery Cases"
        value={null}
        status="unavailable"
        explanation="Total failed delivery cases."
        icon={Activity}
      />,
    );
    assert.match(kpiHtml, /—/);
    assert.match(kpiHtml, /Currently unavailable/);
    assert.doesNotMatch(kpiHtml, />0</);

    const ndrChartHtml = renderToStaticMarkup(
      <NdrReasonChart
        status="unavailable"
        reasons={[]}
        statuses={[]}
        totalCases={null}
        onRetry={() => {}}
      />,
    );
    assert.match(ndrChartHtml, /Total: —/);
    assert.match(ndrChartHtml, /Delivery reasons unavailable/);
    assert.match(ndrChartHtml, /Try Again/);
    assert.doesNotMatch(ndrChartHtml, /Total: 0/);
    assert.doesNotMatch(ndrChartHtml, /No delivery issues found/);

    const recoveryChartHtml = renderToStaticMarkup(
      <RecoveryStatusChart
        status="unavailable"
        byStatus={[]}
        byType={[]}
        totalOperations={null}
        onRetry={() => {}}
      />,
    );
    assert.match(recoveryChartHtml, /Total: —/);
    assert.match(recoveryChartHtml, /Recovery summary unavailable/);
    assert.doesNotMatch(recoveryChartHtml, /Total: 0/);
    assert.doesNotMatch(recoveryChartHtml, /No recovery activity yet/);

    const recentNdrHtml = renderToStaticMarkup(
      <RecentNdrTable status="unavailable" items={[]} onRetry={() => {}} />,
    );
    assert.match(recentNdrHtml, /Recent delivery issues unavailable/);
    assert.doesNotMatch(recentNdrHtml, /No delivery issues found/);

    const recentOpsHtml = renderToStaticMarkup(
      <RecentOperationsTable status="unavailable" items={[]} onRetry={() => {}} />,
    );
    assert.match(recentOpsHtml, /Recent recovery activity unavailable/);
    assert.doesNotMatch(recentOpsHtml, /No recovery activity yet/);
  });

  it("renders zero counts and honest empty states ONLY when confirmed empty by API", () => {
    const kpiHtml = renderToStaticMarkup(
      <KpiCard
        label="Failed Delivery Cases"
        value={0}
        status="ready"
        explanation="Total failed delivery cases."
        icon={Activity}
      />,
    );
    assert.match(kpiHtml, />0</);

    const ndrEmptyHtml = renderToStaticMarkup(
      <NdrReasonChart
        status="empty"
        reasons={[]}
        statuses={[]}
        totalCases={0}
      />,
    );
    assert.match(ndrEmptyHtml, /Total: 0/);
    assert.match(ndrEmptyHtml, /No delivery issues found/);

    const recEmptyHtml = renderToStaticMarkup(
      <RecoveryStatusChart
        status="empty"
        byStatus={SAMPLE_EMPTY_SUMMARY.recovery_by_status}
        byType={[]}
        totalOperations={0}
      />,
    );
    assert.match(recEmptyHtml, /Total: 0/);
    assert.match(recEmptyHtml, /No recovery activity yet/);

    const recentNdrEmptyHtml = renderToStaticMarkup(
      <RecentNdrTable status="empty" items={[]} />,
    );
    assert.match(recentNdrEmptyHtml, /No delivery issues found/);

    const recentOpsEmptyHtml = renderToStaticMarkup(
      <RecentOperationsTable status="empty" items={[]} />,
    );
    assert.match(recentOpsEmptyHtml, /No recovery activity yet/);
  });

  it("renders non-zero metrics, distribution bars, and activity tables using business labels only", () => {
    const ndrReadyHtml = renderToStaticMarkup(
      <NdrReasonChart
        status="ready"
        reasons={SAMPLE_NON_ZERO_SUMMARY.ndr_by_reason}
        statuses={SAMPLE_NON_ZERO_SUMMARY.ndr_by_status}
        totalCases={SAMPLE_NON_ZERO_SUMMARY.ndr_summary.total_cases}
      />,
    );
    assert.match(ndrReadyHtml, /Total: 12/);
    assert.match(ndrReadyHtml, /Why Deliveries Failed/);
    assert.match(ndrReadyHtml, /Customer Not Reachable/);
    assert.doesNotMatch(ndrReadyHtml, /CUSTOMER_NOT_REACHABLE/);

    const recReadyHtml = renderToStaticMarkup(
      <RecoveryStatusChart
        status="ready"
        byStatus={SAMPLE_NON_ZERO_SUMMARY.recovery_by_status}
        byType={SAMPLE_NON_ZERO_SUMMARY.recovery_by_type}
        totalOperations={SAMPLE_NON_ZERO_SUMMARY.recovery_summary.total_operations}
      />,
    );
    assert.match(recReadyHtml, /Total: 6/);
    assert.match(recReadyHtml, /Awaiting Confirmation/);
    assert.doesNotMatch(recReadyHtml, /UNKNOWN_PENDING_RECONCILIATION|tms_operations/);

    const recentNdrReadyHtml = renderToStaticMarkup(
      <RecentNdrTable status="ready" items={SAMPLE_NON_ZERO_SUMMARY.recent_ndrs} />,
    );
    assert.match(recentNdrReadyHtml, /DLV100001/);
    assert.doesNotMatch(recentNdrReadyHtml, /CUSTOMER_NOT_REACHABLE/);

    const recentOpsReadyHtml = renderToStaticMarkup(
      <RecentOperationsTable
        status="ready"
        items={SAMPLE_NON_ZERO_SUMMARY.recent_operations}
      />,
    );
    assert.match(recentOpsReadyHtml, /DLV100001/);
    assert.match(recentOpsReadyHtml, /Confirmed/);
    assert.doesNotMatch(recentOpsReadyHtml, /reattempt<\/div>/);
  });
});
