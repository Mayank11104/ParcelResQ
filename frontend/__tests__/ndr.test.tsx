import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { DashboardApiError } from "@/features/dashboard/api";
import { fetchNdrDetail, fetchNdrList } from "@/features/ndr/api";
import {
  DEFAULT_NDR_FILTERS,
  buildNdrQueryString,
  parseNdrFiltersFromSearchParams,
} from "@/features/ndr/filters";
import { NdrDetailContent } from "@/features/ndr/ndr-detail-content";
import { NdrFilters } from "@/features/ndr/ndr-filters";
import { resolveNdrListStatus } from "@/features/ndr/ndr-management-view";
import { NdrPagination } from "@/features/ndr/ndr-pagination";
import { NdrTable } from "@/features/ndr/ndr-table";
import {
  type NdrCaseDetail,
  type NdrCaseSummary,
  type NdrListResponse,
  isValidNdrCaseDetailSafe,
} from "@/features/ndr/types";
import {
  handleNdrDetailProxy,
  handleNdrListProxy,
} from "@/lib/backend-proxy";

const ORIGINAL_ENV = {
  PARCELRESQ_BACKEND_URL: process.env.PARCELRESQ_BACKEND_URL,
  OPS_API_KEY: process.env.OPS_API_KEY,
  DELLIVERY_TMS_API_KEY: process.env.DELLIVERY_TMS_API_KEY,
};
const ORIGINAL_FETCH = globalThis.fetch;

const SAMPLE_CASE_ID = "11111111-1111-4111-8111-111111111111";

const SAMPLE_NDR_ITEM: NdrCaseSummary = {
  id: SAMPLE_CASE_ID,
  ndr_id: "NDR-9001",
  awb: "DLV900001",
  brand: "Wakefit",
  reason_code: "CUSTOMER_NOT_REACHABLE",
  courier_remark: "Phone switched off at doorstep",
  attempt_no: 2,
  attempted_at: "2026-12-25T05:10:00Z",
  preferred_language: "hi",
  ndr_status: "open",
  delivery_status: "NDR",
  payment_mode: "COD",
  cod_amount: 1499,
  address_city: "Bengaluru",
  address_pincode: "560038",
  ingestion_source: "polling",
  created_at: "2026-12-25T05:12:00Z",
  updated_at: "2026-12-25T05:15:00Z",
};

const SAMPLE_LIST_RESPONSE: NdrListResponse = {
  items: [SAMPLE_NDR_ITEM],
  page: 1,
  per_page: 20,
  total: 1,
  total_pages: 1,
};

const SAMPLE_EMPTY_LIST_RESPONSE: NdrListResponse = {
  items: [],
  page: 1,
  per_page: 20,
  total: 0,
  total_pages: 0,
};

const RAW_BACKEND_DETAIL = {
  ...SAMPLE_NDR_ITEM,
  shipment: {
    id: "22222222-2222-4222-8222-222222222222",
    awb: "DLV900001",
    brand: "Wakefit",
    delivery_status: "NDR",
    payment_mode: "COD",
    cod_amount: 1499,
    customer_display_name: "A*** S***",
    customer_phone_masked: "+91******1521",
    address_city: "Bengaluru",
    address_pincode: "560038",
    address_landmark: "Near Indiranagar Metro",
    items_summary: [{ sku: "WF-MAT-01", name: "Orthopedic Pillow", qty: 1 }],
    next_attempt_date: "2026-12-26",
    next_attempt_slot: "afternoon",
    opted_out: false,
    payment_link: "https://pay.dellivery.example/secret-token-xyz?sig=123",
    last_synced_at: "2026-12-25T05:14:00Z",
    created_at: "2026-12-25T05:11:00Z",
    updated_at: "2026-12-25T05:14:00Z",
  },
};

afterEach(() => {
  for (const [k, v] of Object.entries(ORIGINAL_ENV)) {
    if (v === undefined) {
      delete process.env[k];
    } else {
      process.env[k] = v;
    }
  }
  globalThis.fetch = ORIGINAL_FETCH;
});

describe("NDR Management BFF Proxy Routes (/api/ndr & /api/ndr/[caseId])", () => {
  it("forwards filters, pagination, and OPS_API_KEY cleanly for GET /api/ndr", async () => {
    process.env.PARCELRESQ_BACKEND_URL = "http://127.0.0.1:8000";
    process.env.OPS_API_KEY = "server_ops_key";
    process.env.DELLIVERY_TMS_API_KEY = "server_tms_key";

    let capturedUrl = "";
    let capturedOps: string | null = null;
    const req = new Request(
      "http://localhost:3000/api/ndr?awb=%20DLV900001%20&status=open&reason_code=ADDRESS_ISSUE&language=null&page=2&per_page=10",
    );
    const resp = await handleNdrListProxy(req, {
      fetchFn: async (url, init) => {
        capturedUrl = String(url);
        capturedOps = new Headers(init?.headers).get("X-Ops-API-Key");
        return new Response(JSON.stringify(SAMPLE_LIST_RESPONSE), {
          status: 200,
        });
      },
    });

    assert.equal(resp.status, 200);
    assert.match(resp.headers.get("Cache-Control") ?? "", /no-store/);
    assert.equal(capturedOps, "server_ops_key");
    assert.match(capturedUrl, /awb=DLV900001/);
    assert.match(capturedUrl, /status=open/);
    assert.match(capturedUrl, /reason_code=ADDRESS_ISSUE/);
    assert.match(capturedUrl, /language=null/);
    assert.match(capturedUrl, /page=2/);
    assert.match(capturedUrl, /per_page=10/);
  });

  it("rejects invalid pagination params and missing OPS_API_KEY cleanly", async () => {
    process.env.OPS_API_KEY = "server_ops_key";
    const badPageResp = await handleNdrListProxy(
      new Request("http://localhost:3000/api/ndr?page=0"),
    );
    assert.equal(badPageResp.status, 400);

    const badPerPageResp = await handleNdrListProxy(
      new Request("http://localhost:3000/api/ndr?per_page=200"),
    );
    assert.equal(badPerPageResp.status, 400);

    delete process.env.OPS_API_KEY;
    const noKeyResp = await handleNdrListProxy(
      new Request("http://localhost:3000/api/ndr"),
      {
        fetchFn: async () => {
          throw new Error("Should not hit upstream without OPS_API_KEY");
        },
      },
    );
    assert.equal(noKeyResp.status, 503);
    assert.equal(
      ((await noKeyResp.json()) as Record<string, unknown>).code,
      "OPS_CONFIG_MISSING",
    );
  });

  it("maps 401, 403, 404, 429, 500, timeout, and malformed list payloads distinctly", async () => {
    process.env.OPS_API_KEY = "server_ops_key";
    const req = new Request("http://localhost:3000/api/ndr");

    const r401 = await handleNdrListProxy(req, {
      fetchFn: async () => new Response("{}", { status: 401 }),
    });
    assert.equal(r401.status, 401);
    assert.equal(((await r401.json()) as Record<string, unknown>).code, "BACKEND_UNAUTHORIZED");

    const r403 = await handleNdrListProxy(req, {
      fetchFn: async () => new Response("{}", { status: 403 }),
    });
    assert.equal(r403.status, 403);
    assert.equal(((await r403.json()) as Record<string, unknown>).code, "BACKEND_FORBIDDEN");

    const r429 = await handleNdrListProxy(req, {
      fetchFn: async () =>
        new Response("{}", { status: 429, headers: { "Retry-After": "18" } }),
    });
    assert.equal(r429.status, 429);
    const b429 = (await r429.json()) as Record<string, unknown>;
    assert.equal(b429.code, "BACKEND_RATE_LIMITED");
    assert.equal(b429.retryAfterSeconds, 18);

    const r500 = await handleNdrListProxy(req, {
      fetchFn: async () => new Response("err", { status: 500 }),
    });
    assert.equal(r500.status, 500);

    const rTimeout = await handleNdrListProxy(req, {
      fetchFn: async () => {
        throw new DOMException("Timed out", "TimeoutError");
      },
    });
    assert.equal(rTimeout.status, 504);

    const rBad = await handleNdrListProxy(req, {
      fetchFn: async () =>
        new Response(JSON.stringify({ items: [{ bad: true }] }), { status: 200 }),
    });
    assert.equal(rBad.status, 502);
  });

  it("strips raw payment_link URLs in GET /api/ndr/[caseId] and validates UUID + 404", async () => {
    process.env.OPS_API_KEY = "server_ops_key";

    const invalidUuid = await handleNdrDetailProxy("not-a-uuid", {
      fetchFn: async () => {
        throw new Error("Should not call backend on invalid UUID");
      },
    });
    assert.equal(invalidUuid.status, 400);
    assert.equal(
      ((await invalidUuid.json()) as Record<string, unknown>).code,
      "INVALID_CASE_ID",
    );

    const notFound = await handleNdrDetailProxy(SAMPLE_CASE_ID, {
      fetchFn: async () =>
        new Response(JSON.stringify({ detail: "Not found" }), { status: 404 }),
    });
    assert.equal(notFound.status, 404);
    assert.equal(
      ((await notFound.json()) as Record<string, unknown>).code,
      "BACKEND_NOT_FOUND",
    );

    const okDetail = await handleNdrDetailProxy(SAMPLE_CASE_ID, {
      fetchFn: async () =>
        new Response(JSON.stringify(RAW_BACKEND_DETAIL), { status: 200 }),
    });
    assert.equal(okDetail.status, 200);
    const body = (await okDetail.json()) as NdrCaseDetail;
    const rawText = JSON.stringify(body);
    assert.equal(body.shipment.payment_link_configured, true);
    assert.equal("payment_link" in body.shipment, false);
    assert.equal(rawText.includes("pay.dellivery.example"), false);
    assert.equal(rawText.includes("secret-token-xyz"), false);
    assert.equal(isValidNdrCaseDetailSafe(body), true);
  });
});

describe("NDR Client API, Filter Parsing, PII & UI States", () => {
  it("parses and serializes exact-match AWB and filters cleanly", () => {
    const parsed = parseNdrFiltersFromSearchParams(
      new URLSearchParams("awb=%20DLV101%20&status=open&language=null&per_page=50&page=3"),
    );
    assert.deepEqual(parsed, {
      awb: "DLV101",
      status: "open",
      reasonCode: "",
      language: "null",
      page: 3,
      perPage: 50,
    });
    assert.equal(
      buildNdrQueryString(parsed),
      "awb=DLV101&status=open&language=null&page=3&per_page=50",
    );
  });

  it("rejects raw payment_link if ever present in client detail validator", async () => {
    globalThis.fetch = async () =>
      new Response(JSON.stringify(RAW_BACKEND_DETAIL), { status: 200 });
    await assert.rejects(fetchNdrDetail(SAMPLE_CASE_ID), (err: unknown) => {
      assert.ok(err instanceof DashboardApiError);
      assert.equal(err.code, "INVALID_PAYLOAD");
      return true;
    });

    globalThis.fetch = async () =>
      new Response(JSON.stringify(SAMPLE_EMPTY_LIST_RESPONSE), { status: 200 });
    const list = await fetchNdrList(DEFAULT_NDR_FILTERS);
    assert.equal(list.total, 0);
  });

  it("renders AWB search label cleanly without autocomplete or datalist", () => {
    const html = renderToStaticMarkup(
      <NdrFilters
        filters={DEFAULT_NDR_FILTERS}
        onApplyFilters={() => {}}
        onResetFilters={() => {}}
      />,
    );
    assert.match(html, /Search by AWB Number/);
    assert.match(html, /Enter the full AWB number/);
    assert.doesNotMatch(html, /Exact Match|by the backend|<datalist/i);
  });

  it("renders loading, unavailable, empty, and ready list states with zero PII on main list", () => {
    assert.equal(
      resolveNdrListStatus({ isLoading: true, data: null }),
      "loading",
    );
    assert.equal(
      resolveNdrListStatus({ isLoading: false, data: null }),
      "unavailable",
    );
    assert.equal(
      resolveNdrListStatus({ isLoading: false, data: SAMPLE_EMPTY_LIST_RESPONSE }),
      "empty",
    );
    assert.equal(
      resolveNdrListStatus({ isLoading: false, data: SAMPLE_LIST_RESPONSE }),
      "ready",
    );

    const unavailableHtml = renderToStaticMarkup(
      <NdrTable
        status="unavailable"
        items={[]}
        hasActiveFilters={false}
        onRetry={() => {}}
      />,
    );
    assert.match(unavailableHtml, /Delivery cases unavailable/);
    assert.match(unavailableHtml, /Try Again/);
    assert.doesNotMatch(unavailableHtml, /No delivery issues found/);
    assert.doesNotMatch(unavailableHtml, /No matching delivery cases found/);

    const emptyHtml = renderToStaticMarkup(
      <NdrTable status="empty" items={[]} hasActiveFilters={false} />,
    );
    assert.match(emptyHtml, /No delivery issues found/);

    const emptyFilteredHtml = renderToStaticMarkup(
      <NdrTable
        status="empty"
        items={[]}
        hasActiveFilters={true}
        onClearFilters={() => {}}
      />,
    );
    assert.match(emptyFilteredHtml, /No matching delivery cases found/);
    assert.match(emptyFilteredHtml, /Clear Filters/);

    const readyHtml = renderToStaticMarkup(
      <NdrTable
        status="ready"
        items={[SAMPLE_NDR_ITEM]}
        hasActiveFilters={false}
      />,
    );
    assert.match(readyHtml, /DLV900001/);
    assert.match(readyHtml, /Wakefit/);
    assert.doesNotMatch(readyHtml, /1521/);
    assert.doesNotMatch(readyHtml, /Indiranagar/);

    const paginationHtml = renderToStaticMarkup(
      <NdrPagination
        page={2}
        perPage={20}
        total={55}
        totalPages={3}
        onPageChange={() => {}}
      />,
    );
    assert.match(paginationHtml, /21–40/);
    assert.match(paginationHtml, /55/);
  });

  it("renders detail view in business language with masked PII, read-only payment status, and zero developer jargon", () => {
    const safeDetail: NdrCaseDetail = {
      ...SAMPLE_NDR_ITEM,
      shipment: {
        id: RAW_BACKEND_DETAIL.shipment.id,
        awb: RAW_BACKEND_DETAIL.shipment.awb,
        brand: RAW_BACKEND_DETAIL.shipment.brand,
        delivery_status: RAW_BACKEND_DETAIL.shipment.delivery_status,
        payment_mode: RAW_BACKEND_DETAIL.shipment.payment_mode,
        cod_amount: RAW_BACKEND_DETAIL.shipment.cod_amount,
        customer_display_name: RAW_BACKEND_DETAIL.shipment.customer_display_name,
        customer_phone_masked: RAW_BACKEND_DETAIL.shipment.customer_phone_masked,
        address_city: RAW_BACKEND_DETAIL.shipment.address_city,
        address_pincode: RAW_BACKEND_DETAIL.shipment.address_pincode,
        address_landmark: RAW_BACKEND_DETAIL.shipment.address_landmark,
        items_summary: RAW_BACKEND_DETAIL.shipment.items_summary,
        next_attempt_date: RAW_BACKEND_DETAIL.shipment.next_attempt_date,
        next_attempt_slot: RAW_BACKEND_DETAIL.shipment.next_attempt_slot,
        opted_out: false,
        payment_link_configured: true,
        last_synced_at: RAW_BACKEND_DETAIL.shipment.last_synced_at,
        created_at: RAW_BACKEND_DETAIL.shipment.created_at,
        updated_at: RAW_BACKEND_DETAIL.shipment.updated_at,
      },
    };

    const html = renderToStaticMarkup(<NdrDetailContent detail={safeDetail} />);
    assert.match(html, /A\*\*\* S\*\*\*/);
    assert.match(html, /\+91\*\*\*\*\*\*1521/);
    assert.match(html, /Cash on Delivery \(COD\) · ₹1,499/);
    assert.match(html, /Item Code: WF-MAT-01/);
    assert.match(html, /hidden for security and non-clickable/);
    assert.match(html, /Delivery Attempt Details/);
    assert.match(html, /Scheduled Reattempt/);
    assert.match(html, /Partner Details Updated/);
    assert.match(html, /Case Activity Dates/);
    assert.match(html, /Step-by-step live courier scan history is unavailable/);
    assert.doesNotMatch(
      html,
      /Reported Via|Scheduled Partner Sync|Real-Time Partner Update|Partner Info Synced|pay\.dellivery\.example|GET \/api|database|CUSTOMER_NOT_REACHABLE|Stage 3|SKU/i,
    );
    assert.doesNotMatch(html, /<a\b/i);
    assert.doesNotMatch(html, /<button\b/i);
  });
});
