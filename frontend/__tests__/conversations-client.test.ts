import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { afterEach, describe, it } from "node:test";
import {
  ConversationApiError,
  createConversation,
  createConversationNote,
  describeConversationError,
  fetchConversationDetail,
  fetchConversationMessages,
  fetchConversationNotes,
  fetchConversations,
  releaseConversationTakeover,
  resolveConversation,
  sendOperatorMessage,
  takeOverConversation,
} from "@/features/conversations/api";
import {
  CONVERSATION_FILTER_OPTIONS,
  DEFAULT_CONVERSATION_FILTER_STATE,
  buildConversationBackendQueryString,
  buildConversationUrlQueryString,
  clearConversationFilters,
  hasActiveConversationFilters,
  parseConversationFiltersFromSearchParams,
} from "@/features/conversations/filters";
import {
  formatAttemptNumber,
  formatConversationLanguage,
  formatLastMessageTimestamp,
  formatMaskedPhone,
  formatNullableReasonLabel,
  formatShipmentLocation,
  getConversationStatusMeta,
  getOptOutStatusMeta,
  getTakeoverStatusMeta,
} from "@/features/conversations/formatters";
import {
  isValidConversationDetail,
  isValidConversationListResponse,
  isValidConversationMessageListResponse,
  isValidConversationNote,
  isValidConversationNoteListResponse,
  isValidConversationSummary,
  isValidCreateConversationResponse,
  isValidOperatorMessageResponse,
} from "@/features/conversations/types";

const ORIGINAL_FETCH = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = ORIGINAL_FETCH;
});

const CONV_ID = "11111111-1111-4111-8111-111111111111";
const NDR_ID = "22222222-2222-4222-8222-222222222222";
const SHIP_ID = "33333333-3333-4333-8333-333333333333";
const MSG_ID = "44444444-4444-4444-8444-444444444444";
const NOTE_ID = "55555555-5555-4555-8555-555555555555";

const VALID_SUMMARY = {
  id: CONV_ID,
  ndr_case_id: NDR_ID,
  shipment_id: SHIP_ID,
  awb: "DLV810001",
  status: "active",
  human_takeover: false,
  assigned_operator: null,
  taken_over_at: null,
  preferred_language: "en",
  unread_operator_count: 0,
  last_message_preview: null,
  last_message_at: null,
  resolved_at: null,
  created_at: "2026-12-25T10:00:00Z",
  updated_at: "2026-12-25T10:00:00Z",
};

const VALID_SHIPMENT_CONTEXT = {
  awb: "DLV810001",
  delivery_status: "NDR",
  ndr_reason_code: null,
  attempt_no: null,
  payment_mode: "COD",
  cod_amount: 950,
  customer_display_name: "M*** P***",
  customer_phone_masked: "+91 ******9090",
  address_city: "Pune",
  address_pincode: "411001",
  opted_out: false,
};

const VALID_MESSAGE = {
  id: MSG_ID,
  conversation_id: CONV_ID,
  sender_role: "operator",
  content: "Reattempt request noted.",
  language: "en",
  delivery_state: "sending",
  idempotency_key: "op-key-1",
  created_at: "2026-12-25T10:05:00Z",
  updated_at: "2026-12-25T10:05:00Z",
};

const VALID_NOTE = {
  id: NOTE_ID,
  conversation_id: CONV_ID,
  note: "Confirmed landmark by phone.",
  author_label: "Operations Lead",
  created_at: "2026-12-25T10:06:00Z",
  updated_at: "2026-12-25T10:06:00Z",
};

describe("Stage 4B.3B Phase 2 — Payload Validators", () => {
  it("validates summary, null shipment_context, nullable NDR fields, message, and note schemas", () => {
    assert.equal(isValidConversationSummary(VALID_SUMMARY), true);
    assert.equal(
      isValidCreateConversationResponse({ ...VALID_SUMMARY, created: true }),
      true,
    );
    assert.equal(
      isValidConversationDetail({ ...VALID_SUMMARY, shipment_context: null }),
      true,
    );
    assert.equal(
      isValidConversationDetail({
        ...VALID_SUMMARY,
        shipment_context: VALID_SHIPMENT_CONTEXT,
      }),
      true,
    );
    assert.equal(
      isValidConversationMessageListResponse({
        items: [VALID_MESSAGE],
        limit: 100,
        offset: 0,
        total: 1,
        has_more: false,
      }),
      true,
    );
    assert.equal(
      isValidOperatorMessageResponse({
        ...VALID_MESSAGE,
        created: true,
        attributed_operator_id: "op-demo-1",
        attributed_operator_name: "Operations Lead",
      }),
      true,
    );
    assert.equal(isValidConversationNote(VALID_NOTE), true);
    assert.equal(
      isValidConversationNoteListResponse({
        items: [VALID_NOTE],
        limit: 100,
        offset: 0,
        total: 1,
        has_more: false,
      }),
      true,
    );
    assert.equal(
      isValidConversationListResponse({
        items: [VALID_SUMMARY],
        total: 1,
        page: 1,
        per_page: 20,
        total_pages: 1,
      }),
      true,
    );
  });

  it("rejects invalid statuses, missing required fields, and forbidden secret properties", () => {
    assert.equal(
      isValidConversationSummary({ ...VALID_SUMMARY, status: "needs_attention" }),
      false,
    );
    assert.equal(
      isValidConversationSummary({ ...VALID_SUMMARY, status: "human_takeover" }),
      false,
    );
    assert.equal(
      isValidConversationSummary({ ...VALID_SUMMARY, customer_token_hash: "leak" }),
      false,
    );
    assert.equal(
      isValidConversationSummary({ ...VALID_SUMMARY, awb: undefined }),
      false,
    );
    assert.equal(
      isValidConversationDetail(VALID_SUMMARY), // missing shipment_context property
      false,
    );
    assert.equal(
      isValidConversationMessageListResponse({
        items: [{ ...VALID_MESSAGE, delivery_state: "delivered_fake" }],
        limit: 100,
        offset: 0,
        total: 1,
        has_more: false,
      }),
      false,
    );
    assert.equal(
      isValidConversationNote({ ...VALID_NOTE, note: undefined }),
      false,
    );
  });
});

describe("Stage 4B.3B Phase 2 — Filter Serialization & Nullable Formatters", () => {
  it("maps all six UI filters accurately to FastAPI query params and URL params", () => {
    assert.equal(CONVERSATION_FILTER_OPTIONS.length, 6);

    assert.equal(
      buildConversationBackendQueryString(DEFAULT_CONVERSATION_FILTER_STATE),
      "page=1&per_page=20",
    );
    assert.equal(
      buildConversationBackendQueryString({
        filter: "active",
        awb: "",
        page: 1,
        perPage: 20,
      }),
      "status=active&page=1&per_page=20",
    );
    assert.equal(
      buildConversationBackendQueryString({
        filter: "awaiting_operator",
        awb: "",
        page: 2,
        perPage: 50,
      }),
      "status=awaiting_operator&page=2&per_page=50",
    );
    assert.equal(
      buildConversationBackendQueryString({
        filter: "awaiting_customer",
        awb: " DLV810001 ",
        page: 1,
        perPage: 10,
      }),
      "status=awaiting_customer&awb=DLV810001&page=1&per_page=10",
    );
    assert.equal(
      buildConversationBackendQueryString({
        filter: "human_takeover",
        awb: "",
        page: 1,
        perPage: 20,
      }),
      "human_takeover=true&page=1&per_page=20",
    );
    assert.equal(
      buildConversationBackendQueryString({
        filter: "resolved",
        awb: "",
        page: -3,
        perPage: 500,
      }),
      "status=resolved&page=1&per_page=100",
    );

    // URL parsing & round-trip + clear
    const parsed = parseConversationFiltersFromSearchParams(
      new URLSearchParams("filter=human_takeover&awb=%20DLV9%20&page=3&per_page=50"),
    );
    assert.deepEqual(parsed, {
      filter: "human_takeover",
      awb: "DLV9",
      page: 3,
      perPage: 50,
    });
    assert.equal(hasActiveConversationFilters(parsed), true);
    assert.equal(
      buildConversationUrlQueryString(parsed),
      "filter=human_takeover&awb=DLV9&page=3&per_page=50",
    );

    const cleared = clearConversationFilters(50);
    assert.deepEqual(cleared, { filter: "all", awb: "", page: 1, perPage: 50 });
    assert.equal(hasActiveConversationFilters(cleared), false);
    assert.equal(buildConversationUrlQueryString(cleared), "per_page=50");
  });

  it("formats nullable shipment context, takeover, language, and timestamp values safely", () => {
    assert.equal(getConversationStatusMeta("active").label, "Active");
    assert.equal(getConversationStatusMeta("awaiting_operator").label, "Needs Attention");
    assert.equal(getTakeoverStatusMeta(false, null).detailLabel, "Automated Assistant Active");
    assert.equal(getTakeoverStatusMeta(true, null).detailLabel, "Automated Replies Paused");
    assert.equal(formatConversationLanguage(null), "Not specified");
    assert.equal(formatConversationLanguage("ta"), "Tamil");
    assert.equal(formatLastMessageTimestamp(null), "No messages yet");
    assert.equal(formatMaskedPhone(null), "Not available");
    assert.equal(formatAttemptNumber(null), "Attempt not recorded");
    assert.equal(formatAttemptNumber(2), "Attempt #2");
    assert.equal(formatNullableReasonLabel(null), "Reason not available");
    assert.equal(formatShipmentLocation("", ""), "Location unavailable");
    assert.equal(getOptOutStatusMeta(false).label, "Reachable for Updates");
    assert.equal(getOptOutStatusMeta(true).label, "Opted Out of Outreach");
  });
});

describe("Stage 4B.3B Phase 2 — Client Conversation API Module", () => {
  it("calls all 10 same-origin BFF routes cleanly without Authorization header or client JWTs", async () => {
    const requests: Array<{
      url: string;
      method: string;
      credentials: RequestCredentials | undefined;
      authHeader: string | null;
      idempotencyHeader: string | null;
      body: string | undefined;
    }> = [];

    globalThis.fetch = (async (input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      const headers = new Headers(init?.headers);
      requests.push({
        url,
        method,
        credentials: init?.credentials,
        authHeader: headers.get("Authorization"),
        idempotencyHeader: headers.get("Idempotency-Key"),
        body: typeof init?.body === "string" ? init.body : undefined,
      });

      if (url.startsWith("/api/conversations?")) {
        return new Response(
          JSON.stringify({ items: [VALID_SUMMARY], total: 1, page: 1, per_page: 20, total_pages: 1 }),
          { status: 200 },
        );
      }
      if (url === "/api/conversations" && method === "POST") {
        return new Response(JSON.stringify({ ...VALID_SUMMARY, created: true }), { status: 201 });
      }
      if (url.endsWith(`/api/conversations/${CONV_ID}`) && method === "GET") {
        return new Response(
          JSON.stringify({ ...VALID_SUMMARY, shipment_context: VALID_SHIPMENT_CONTEXT }),
          { status: 200 },
        );
      }
      if (url.includes("/messages?") && method === "GET") {
        return new Response(
          JSON.stringify({ items: [VALID_MESSAGE], limit: 50, offset: 0, total: 1, has_more: false }),
          { status: 200 },
        );
      }
      if (url.endsWith("/messages") && method === "POST") {
        return new Response(
          JSON.stringify({
            ...VALID_MESSAGE,
            created: true,
            attributed_operator_id: "op-demo-1",
            attributed_operator_name: "Operations Lead",
          }),
          { status: 201 },
        );
      }
      if (url.includes("/notes?") && method === "GET") {
        return new Response(
          JSON.stringify({ items: [VALID_NOTE], limit: 25, offset: 0, total: 1, has_more: false }),
          { status: 200 },
        );
      }
      if (url.endsWith("/notes") && method === "POST") {
        return new Response(JSON.stringify(VALID_NOTE), { status: 201 });
      }
      return new Response(JSON.stringify(VALID_SUMMARY), { status: 200 });
    }) as typeof fetch;

    const listResp = await fetchConversations({
      filter: "human_takeover",
      awb: "DLV810001",
      page: 2,
      perPage: 20,
    });
    assert.equal(listResp.items.length, 1);

    const createResp = await createConversation({ ndr_case_id: NDR_ID, preferred_language: "en" });
    assert.equal(createResp.created, true);

    const detailResp = await fetchConversationDetail(CONV_ID);
    assert.equal(detailResp.shipment_context?.opted_out, false);

    const msgsResp = await fetchConversationMessages(CONV_ID, { limit: 50, offset: 0 });
    assert.equal(msgsResp.items[0]?.delivery_state, "sending");

    const sendResp = await sendOperatorMessage(
      CONV_ID,
      { content: "Reattempt request noted.", language: "en" },
      { idempotencyKey: "caller-owned-key-1" },
    );
    assert.equal(sendResp.delivery_state, "sending");
    assert.equal(sendResp.created, true);

    const notesResp = await fetchConversationNotes(CONV_ID, { limit: 25, offset: 0 });
    assert.equal(notesResp.items[0]?.author_label, "Operations Lead");

    await createConversationNote(CONV_ID, { note: "Confirmed landmark." });
    await takeOverConversation(CONV_ID);
    await releaseConversationTakeover(CONV_ID);
    await resolveConversation(CONV_ID);

    assert.equal(requests.length, 10);
    for (const r of requests) {
      assert.equal(r.url.startsWith("/api/conversations"), true, `Non-BFF URL: ${r.url}`);
      assert.equal(r.credentials, "same-origin");
      assert.equal(r.authHeader, null);
    }
    assert.equal(requests[0]?.url, "/api/conversations?human_takeover=true&awb=DLV810001&page=2&per_page=20");
    assert.equal(requests[4]?.idempotencyHeader, "caller-owned-key-1");

    // Verify browser client source code never references JWTs, tokens, or fastAPI URLs
    const apiSrc = fs.readFileSync(
      path.resolve(__dirname, "../../../features/conversations/api.ts"),
      "utf8",
    );
    assert.equal(apiSrc.includes("Authorization"), false);
    assert.equal(apiSrc.includes("localStorage"), false);
    assert.equal(apiSrc.includes("127.0.0.1"), false);
  });

  it("handles malformed JSON, invalid schemas, timeouts, network errors, and 400..504 status categories accurately", async () => {
    const errorStatuses: Array<{
      status: number;
      code: string;
      expectedCategory: string;
      expectedSignIn: boolean;
    }> = [
      { status: 400, code: "CONVERSATION_BAD_REQUEST", expectedCategory: "validation", expectedSignIn: false },
      { status: 401, code: "OPERATOR_UNAUTHORIZED", expectedCategory: "unauthorized", expectedSignIn: true },
      { status: 403, code: "WORKSPACE_FORBIDDEN", expectedCategory: "forbidden", expectedSignIn: false },
      { status: 404, code: "CONVERSATION_NOT_FOUND", expectedCategory: "not_found", expectedSignIn: false },
      { status: 409, code: "CONVERSATION_CONFLICT", expectedCategory: "conflict", expectedSignIn: false },
      { status: 422, code: "VALIDATION_ERROR", expectedCategory: "validation", expectedSignIn: false },
      { status: 502, code: "BACKEND_UNREACHABLE", expectedCategory: "unavailable", expectedSignIn: false },
      { status: 503, code: "BACKEND_SERVICE_UNAVAILABLE", expectedCategory: "unavailable", expectedSignIn: false },
      { status: 504, code: "BACKEND_TIMEOUT", expectedCategory: "timeout", expectedSignIn: false },
    ];

    for (const c of errorStatuses) {
      globalThis.fetch = (async () =>
        new Response(
          JSON.stringify({
            error: `Sanitized message for ${c.status}`,
            code: c.code,
            statusCode: c.status,
          }),
          { status: c.status },
        )) as typeof fetch;

      let caught: unknown;
      try {
        await fetchConversationDetail(CONV_ID);
      } catch (err) {
        caught = err;
      }
      assert.ok(caught instanceof ConversationApiError);
      assert.equal(caught.category, c.expectedCategory);
      assert.equal(caught.statusCode, c.status);
      const banner = describeConversationError(caught);
      assert.equal(banner.requiresSignIn, c.expectedSignIn);
    }

    // Malformed JSON on 200 -> invalid_response (never empty array fallback)
    globalThis.fetch = (async () => new Response("not-json", { status: 200 })) as typeof fetch;
    await assert.rejects(
      () => fetchConversations(DEFAULT_CONVERSATION_FILTER_STATE),
      (err: unknown) =>
        err instanceof ConversationApiError && err.category === "invalid_response",
    );

    // Invalid schema on 200 -> invalid_response
    globalThis.fetch = (async () =>
      new Response(JSON.stringify({ items: [{ bad: true }] }), { status: 200 })) as typeof fetch;
    await assert.rejects(
      () => fetchConversations(DEFAULT_CONVERSATION_FILTER_STATE),
      (err: unknown) =>
        err instanceof ConversationApiError && err.category === "invalid_response",
    );

    // Network failure -> unavailable (502)
    globalThis.fetch = (async () => {
      throw new TypeError("Failed to fetch");
    }) as typeof fetch;
    await assert.rejects(
      () => fetchConversationDetail(CONV_ID),
      (err: unknown) =>
        err instanceof ConversationApiError &&
        err.category === "unavailable" &&
        err.statusCode === 502,
    );

    // Request timeout -> timeout (504, distinct from 401 and unavailable)
    globalThis.fetch = ((_url, init) =>
      new Promise((_resolve, reject) => {
        init?.signal?.addEventListener(
          "abort",
          () => reject(init.signal?.reason ?? new DOMException("Timed out", "TimeoutError")),
          { once: true },
        );
      })) as typeof fetch;
    await assert.rejects(
      () => fetchConversationDetail(CONV_ID, { timeoutMs: 15 }),
      (err: unknown) =>
        err instanceof ConversationApiError &&
        err.category === "timeout" &&
        err.statusCode === 504 &&
        describeConversationError(err).requiresSignIn === false,
    );

    // Idempotency-Key pass-through and never fabricated silently when omitted
    let observedHeaders: Headers | null = null;
    globalThis.fetch = (async (_url, init) => {
      observedHeaders = new Headers(init?.headers);
      return new Response(
        JSON.stringify({
          ...VALID_MESSAGE,
          delivery_state: "sending",
          created: false,
          attributed_operator_id: "op-demo-1",
          attributed_operator_name: "Operations Lead",
        }),
        { status: 200 },
      );
    }) as typeof fetch;

    const retryResp = await sendOperatorMessage(
      CONV_ID,
      { content: "Checking retry" },
      { idempotencyKey: "fixed-retry-key-99" },
    );
    assert.equal(retryResp.created, false);
    assert.equal(retryResp.delivery_state, "sending");
    assert.equal(observedHeaders!.get("Idempotency-Key"), "fixed-retry-key-99");

    // Calling without idempotencyKey must NOT invent one silently in browser client
    await sendOperatorMessage(CONV_ID, { content: "No key supplied" });
    assert.equal(observedHeaders!.get("Idempotency-Key"), null);
  });
});
