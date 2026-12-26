import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { afterEach, describe, it } from "node:test";
import * as conversationsCollectionRoute from "@/app/api/conversations/route";
import * as conversationDetailRoute from "@/app/api/conversations/[conversationId]/route";
import * as conversationMessagesRoute from "@/app/api/conversations/[conversationId]/messages/route";
import * as conversationNotesRoute from "@/app/api/conversations/[conversationId]/notes/route";
import * as conversationReleaseRoute from "@/app/api/conversations/[conversationId]/release/route";
import * as conversationResolveRoute from "@/app/api/conversations/[conversationId]/resolve/route";
import * as conversationTakeoverRoute from "@/app/api/conversations/[conversationId]/takeover/route";
import { DEV_OPERATOR_COOKIE_NAME, PROD_OPERATOR_COOKIE_NAME } from "@/lib/auth-server";
import {
  handleConversationCreateRoute,
  handleConversationDetailRoute,
  handleConversationMessageCreateRoute,
  handleConversationMessagesListRoute,
  handleConversationNoteCreateRoute,
  handleConversationNotesListRoute,
  handleConversationReleaseRoute,
  handleConversationResolveRoute,
  handleConversationTakeoverRoute,
  handleConversationsListRoute,
} from "@/lib/conversations-server";
import { NextRequest } from "next/server";

const ORIGINAL_ENV = {
  NODE_ENV: process.env.NODE_ENV,
  PARCELRESQ_BACKEND_URL: process.env.PARCELRESQ_BACKEND_URL,
  OPS_API_KEY: process.env.OPS_API_KEY,
  DELLIVERY_TMS_API_KEY: process.env.DELLIVERY_TMS_API_KEY,
};
const ORIGINAL_FETCH = globalThis.fetch;

function restoreEnv() {
  (process.env as Record<string, string | undefined>).NODE_ENV = ORIGINAL_ENV.NODE_ENV;
  for (const key of [
    "PARCELRESQ_BACKEND_URL",
    "OPS_API_KEY",
    "DELLIVERY_TMS_API_KEY",
  ] as const) {
    const val = ORIGINAL_ENV[key];
    if (val === undefined) {
      delete process.env[key];
    } else {
      process.env[key] = val;
    }
  }
  globalThis.fetch = ORIGINAL_FETCH;
}

afterEach(() => {
  restoreEnv();
});

const CONV_ID = "11111111-1111-4111-8111-111111111111";
const NDR_ID = "22222222-2222-4222-8222-222222222222";
const SHIP_ID = "33333333-3333-4333-8333-333333333333";
const MSG_ID = "44444444-4444-4444-8444-444444444444";
const NOTE_ID = "55555555-5555-4555-8555-555555555555";
const SECRET_JWT = "jwt.header.secret_token_never_expose";
const SECRET_OPS_KEY = "ops_secret_must_never_be_forwarded";
const SECRET_TMS_KEY = "tms_secret_must_never_be_forwarded";

const SAMPLE_SUMMARY = {
  id: CONV_ID,
  ndr_case_id: NDR_ID,
  shipment_id: SHIP_ID,
  awb: "DLV800001",
  status: "active",
  human_takeover: false,
  assigned_operator: null,
  taken_over_at: null,
  preferred_language: "en",
  unread_operator_count: 1,
  last_message_preview: "Need afternoon delivery slot",
  last_message_at: "2026-12-25T10:00:00Z",
  resolved_at: null,
  created_at: "2026-12-25T09:50:00Z",
  updated_at: "2026-12-25T10:00:00Z",
};

const SAMPLE_DETAIL = {
  ...SAMPLE_SUMMARY,
  shipment_context: {
    awb: "DLV800001",
    delivery_status: "NDR",
    ndr_reason_code: "COD_NOT_READY",
    attempt_no: 1,
    payment_mode: "COD",
    cod_amount: 1200,
    customer_display_name: "A*** R***",
    customer_phone_masked: "+91 ******8811",
    address_city: "Bengaluru",
    address_pincode: "560038",
    opted_out: false,
  },
};

const SAMPLE_MESSAGE = {
  id: MSG_ID,
  conversation_id: CONV_ID,
  sender_role: "operator",
  content: "Scheduled your callback.",
  language: "en",
  delivery_state: "sending",
  idempotency_key: "idem-op-1",
  created_at: "2026-12-25T10:05:00Z",
  updated_at: "2026-12-25T10:05:00Z",
};

const SAMPLE_NOTE = {
  id: NOTE_ID,
  conversation_id: CONV_ID,
  note: "Customer confirmed landmark by gate 2.",
  author_label: "Operations Lead",
  created_at: "2026-12-25T10:06:00Z",
  updated_at: "2026-12-25T10:06:00Z",
};

function setupEnv() {
  (process.env as Record<string, string | undefined>).NODE_ENV = "development";
  process.env.PARCELRESQ_BACKEND_URL = "http://127.0.0.1:8000";
  process.env.OPS_API_KEY = SECRET_OPS_KEY;
  process.env.DELLIVERY_TMS_API_KEY = SECRET_TMS_KEY;
}

function makeReq(
  url: string,
  options: {
    method?: string;
    cookie?: string | null;
    origin?: string | null;
    referer?: string | null;
    authorization?: string | null;
    idempotencyKey?: string | null;
    body?: string;
  } = {},
): Request {
  const headers = new Headers({
    Host: "localhost:3000",
  });
  if (options.cookie !== null) {
    headers.set(
      "Cookie",
      options.cookie ?? `${DEV_OPERATOR_COOKIE_NAME}=${SECRET_JWT}`,
    );
  }
  if (options.origin !== null && options.method === "POST") {
    headers.set("Origin", options.origin ?? "http://localhost:3000");
  }
  if (options.referer) {
    headers.set("Referer", options.referer);
  }
  if (options.authorization) {
    headers.set("Authorization", options.authorization);
  }
  if (options.idempotencyKey) {
    headers.set("Idempotency-Key", options.idempotencyKey);
  }
  if (options.body !== undefined) {
    headers.set("Content-Type", "application/json");
  }

  return new Request(url, {
    method: options.method ?? "GET",
    headers,
    ...(options.body !== undefined ? { body: options.body } : {}),
  });
}

describe("Stage 4B.3B Phase 1 — Conversation BFF Authentication & Header Isolation", () => {
  it("rejects missing cookies with 401 across all 10 endpoint handlers without contacting backend", async () => {
    setupEnv();
    let backendCalls = 0;
    const spyFetch: typeof fetch = async () => {
      backendCalls += 1;
      return new Response("unexpected", { status: 500 });
    };

    const responses = await Promise.all([
      handleConversationsListRoute(
        makeReq("http://localhost:3000/api/conversations", { cookie: null }),
        { fetchFn: spyFetch },
      ),
      handleConversationCreateRoute(
        makeReq("http://localhost:3000/api/conversations", {
          method: "POST",
          cookie: null,
          body: JSON.stringify({ ndr_case_id: NDR_ID }),
        }),
        { fetchFn: spyFetch },
      ),
      handleConversationDetailRoute(
        CONV_ID,
        makeReq(`http://localhost:3000/api/conversations/${CONV_ID}`, { cookie: null }),
        { fetchFn: spyFetch },
      ),
      handleConversationMessagesListRoute(
        CONV_ID,
        makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/messages`, { cookie: null }),
        { fetchFn: spyFetch },
      ),
      handleConversationMessageCreateRoute(
        CONV_ID,
        makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/messages`, {
          method: "POST",
          cookie: null,
          body: JSON.stringify({ content: "Hello" }),
        }),
        { fetchFn: spyFetch },
      ),
      handleConversationNotesListRoute(
        CONV_ID,
        makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/notes`, { cookie: null }),
        { fetchFn: spyFetch },
      ),
      handleConversationNoteCreateRoute(
        CONV_ID,
        makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/notes`, {
          method: "POST",
          cookie: null,
          body: JSON.stringify({ note: "Private check" }),
        }),
        { fetchFn: spyFetch },
      ),
      handleConversationTakeoverRoute(
        CONV_ID,
        makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/takeover`, {
          method: "POST",
          cookie: null,
        }),
        { fetchFn: spyFetch },
      ),
      handleConversationReleaseRoute(
        CONV_ID,
        makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/release`, {
          method: "POST",
          cookie: null,
        }),
        { fetchFn: spyFetch },
      ),
      handleConversationResolveRoute(
        CONV_ID,
        makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/resolve`, {
          method: "POST",
          cookie: null,
        }),
        { fetchFn: spyFetch },
      ),
    ]);

    for (const resp of responses) {
      assert.equal(resp.status, 401);
    }
    assert.equal(backendCalls, 0);
  });

  it("ignores client Authorization headers/query tokens, forwards cookie JWT only in Bearer header, never forwards Ops/TMS keys, and clears both cookies on upstream 401", async () => {
    setupEnv();
    const captured: Array<{
      url: string;
      method: string;
      auth: string | null;
      ops: string | null;
      tms: string | null;
    }> = [];

    const mockFetch: typeof fetch = async (input, init) => {
      const headers = new Headers(init?.headers);
      captured.push({
        url: String(input),
        method: init?.method ?? "GET",
        auth: headers.get("Authorization"),
        ops: headers.get("X-Ops-API-Key"),
        tms: headers.get("X-TMS-API-Key"),
      });

      if (String(input).includes("/notes")) {
        return new Response(JSON.stringify({ detail: "Expired JWT" }), {
          status: 401,
        });
      }
      return new Response(
        JSON.stringify({
          items: [SAMPLE_SUMMARY],
          total: 1,
          page: 1,
          per_page: 20,
          total_pages: 1,
        }),
        { status: 200 },
      );
    };

    const okList = await handleConversationsListRoute(
      makeReq("http://localhost:3000/api/conversations?page=1&per_page=20", {
        authorization: "Bearer attacker_header_token",
      }),
      { fetchFn: mockFetch },
    );
    assert.equal(okList.status, 200);
    const listText = await okList.text();
    assert.equal(listText.includes(SECRET_JWT), false);
    assert.equal(listText.includes(SECRET_OPS_KEY), false);
    assert.equal(listText.includes(SECRET_TMS_KEY), false);
    assert.equal(captured[0]?.auth, `Bearer ${SECRET_JWT}`);
    assert.equal(captured[0]?.ops, null);
    assert.equal(captured[0]?.tms, null);

    // Upstream 401 must clear both dev and prod cookies
    const expiredNotes = await handleConversationNotesListRoute(
      CONV_ID,
      makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/notes`),
      { fetchFn: mockFetch },
    );
    assert.equal(expiredNotes.status, 401);
    const setCookies = expiredNotes.headers.getSetCookie
      ? expiredNotes.headers.getSetCookie().join("; ")
      : (expiredNotes.headers.get("set-cookie") ?? "");
    assert.ok(setCookies.includes(DEV_OPERATOR_COOKIE_NAME));
    assert.ok(setCookies.includes(PROD_OPERATOR_COOKIE_NAME));
    assert.match(setCookies, /Max-Age=0/i);
  });
});

describe("Stage 4B.3B Phase 1 — CSRF Same-Origin Enforcement Across Every POST Handler", () => {
  it("enforces Origin/Referer requirement on all 6 POST conversation routes", async () => {
    setupEnv();
    const postCases: Array<
      (origin: string | null, referer?: string | null) => Promise<Response>
    > = [
      (origin, referer) =>
        handleConversationCreateRoute(
          makeReq("http://localhost:3000/api/conversations", {
            method: "POST",
            origin,
            referer,
            body: JSON.stringify({ ndr_case_id: NDR_ID }),
          }),
        ),
      (origin, referer) =>
        handleConversationMessageCreateRoute(
          CONV_ID,
          makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/messages`, {
            method: "POST",
            origin,
            referer,
            body: JSON.stringify({ content: "Test message" }),
          }),
        ),
      (origin, referer) =>
        handleConversationNoteCreateRoute(
          CONV_ID,
          makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/notes`, {
            method: "POST",
            origin,
            referer,
            body: JSON.stringify({ note: "Test note" }),
          }),
        ),
      (origin, referer) =>
        handleConversationTakeoverRoute(
          CONV_ID,
          makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/takeover`, {
            method: "POST",
            origin,
            referer,
          }),
        ),
      (origin, referer) =>
        handleConversationReleaseRoute(
          CONV_ID,
          makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/release`, {
            method: "POST",
            origin,
            referer,
          }),
        ),
      (origin, referer) =>
        handleConversationResolveRoute(
          CONV_ID,
          makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/resolve`, {
            method: "POST",
            origin,
            referer,
          }),
        ),
    ];

    for (const runCase of postCases) {
      assert.equal((await runCase(null, null)).status, 403);
      assert.equal((await runCase("https://attacker.example", null)).status, 403);
      assert.equal((await runCase("null", null)).status, 403);
      assert.equal(
        (await runCase("http://localhost:3000", "https://attacker.example/login")).status,
        403,
      );
    }
  });
});

describe("Stage 4B.3B Phase 1 — Input Validation, Strict Contracts & Idempotency", () => {
  it("rejects invalid UUIDs, invalid query params, malformed JSON, and extra body fields", async () => {
    setupEnv();
    let backendCalls = 0;
    const spyFetch: typeof fetch = async () => {
      backendCalls += 1;
      return new Response("{}", { status: 200 });
    };

    // Invalid conversation UUID -> 400
    assert.equal(
      (
        await handleConversationDetailRoute(
          "not-a-uuid",
          makeReq("http://localhost:3000/api/conversations/not-a-uuid"),
          { fetchFn: spyFetch },
        )
      ).status,
      400,
    );
    assert.equal(
      (
        await handleConversationTakeoverRoute(
          "../etc/passwd",
          makeReq("http://localhost:3000/api/conversations/x/takeover", {
            method: "POST",
          }),
          { fetchFn: spyFetch },
        )
      ).status,
      400,
    );

    // Invalid list/child query parameters -> 400
    const badQueries = [
      "http://localhost:3000/api/conversations?status=invalid_state",
      "http://localhost:3000/api/conversations?human_takeover=maybe",
      "http://localhost:3000/api/conversations?page=0",
      "http://localhost:3000/api/conversations?per_page=101",
      "http://localhost:3000/api/conversations?awb=",
      "http://localhost:3000/api/conversations?tenant_id=forged",
      `http://localhost:3000/api/conversations/${CONV_ID}/messages?limit=201`,
      `http://localhost:3000/api/conversations/${CONV_ID}/notes?offset=-1`,
      `http://localhost:3000/api/conversations/${CONV_ID}/notes?tms_key_hash=evil`,
    ];
    for (const url of badQueries) {
      const resp = url.includes("/messages")
        ? await handleConversationMessagesListRoute(CONV_ID, makeReq(url), { fetchFn: spyFetch })
        : url.includes("/notes")
          ? await handleConversationNotesListRoute(CONV_ID, makeReq(url), { fetchFn: spyFetch })
          : await handleConversationsListRoute(makeReq(url), { fetchFn: spyFetch });
      assert.equal(resp.status, 400, `Expected 400 for ${url}`);
    }

    // Malformed JSON -> 400
    assert.equal(
      (
        await handleConversationCreateRoute(
          makeReq("http://localhost:3000/api/conversations", {
            method: "POST",
            body: "{broken-json",
          }),
          { fetchFn: spyFetch },
        )
      ).status,
      400,
    );
    assert.equal(
      (
        await handleConversationMessageCreateRoute(
          CONV_ID,
          makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/messages`, {
            method: "POST",
            body: "{broken",
          }),
          { fetchFn: spyFetch },
        )
      ).status,
      400,
    );

    // Extra / forged fields rejected -> 422
    assert.equal(
      (
        await handleConversationCreateRoute(
          makeReq("http://localhost:3000/api/conversations", {
            method: "POST",
            body: JSON.stringify({
              ndr_case_id: NDR_ID,
              shipment_id: SHIP_ID,
              awb: "FORGED",
            }),
          }),
          { fetchFn: spyFetch },
        )
      ).status,
      422,
    );
    assert.equal(
      (
        await handleConversationMessageCreateRoute(
          CONV_ID,
          makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/messages`, {
            method: "POST",
            body: JSON.stringify({ content: "hi", sender_role: "assistant" }),
          }),
          { fetchFn: spyFetch },
        )
      ).status,
      422,
    );
    assert.equal(
      (
        await handleConversationNoteCreateRoute(
          CONV_ID,
          makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/notes`, {
            method: "POST",
            body: JSON.stringify({ note: "ok", author_label: "Spoofed" }),
          }),
          { fetchFn: spyFetch },
        )
      ).status,
      422,
    );
    assert.equal(
      (
        await handleConversationTakeoverRoute(
          CONV_ID,
          makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/takeover`, {
            method: "POST",
            body: JSON.stringify({ assigned_operator: "Spoofed" }),
          }),
          { fetchFn: spyFetch },
        )
      ).status,
      422,
    );
    assert.equal(backendCalls, 0);
  });

  it("preserves exact Idempotency-Key across retries, preserves delivery_state='sending', and maps 409 conflicts", async () => {
    setupEnv();
    const seenKeys: Array<string | null> = [];
    let mode: "created" | "replay" | "conflict" = "created";

    const mockFetch: typeof fetch = async (_url, init) => {
      const headers = new Headers(init?.headers);
      seenKeys.push(headers.get("Idempotency-Key"));

      if (mode === "conflict") {
        return new Response(
          JSON.stringify({
            detail: "Idempotency key was already used with different message content",
          }),
          { status: 409 },
        );
      }

      return new Response(
        JSON.stringify({
          ...SAMPLE_MESSAGE,
          created: mode === "created",
          attributed_operator_id: "op-demo-1",
          attributed_operator_name: "Operations Lead",
        }),
        { status: mode === "created" ? 201 : 200 },
      );
    };

    const req1 = await handleConversationMessageCreateRoute(
      CONV_ID,
      makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/messages`, {
        method: "POST",
        idempotencyKey: "client-retry-key-42",
        body: JSON.stringify({ content: "Checking slot.", language: "en" }),
      }),
      { fetchFn: mockFetch },
    );
    assert.equal(req1.status, 201);
    const body1 = (await req1.json()) as { delivery_state: string; created: boolean };
    assert.equal(body1.delivery_state, "sending");
    assert.equal(body1.created, true);

    mode = "replay";
    const req2 = await handleConversationMessageCreateRoute(
      CONV_ID,
      makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/messages`, {
        method: "POST",
        idempotencyKey: "client-retry-key-42",
        body: JSON.stringify({ content: "Checking slot.", language: "en" }),
      }),
      { fetchFn: mockFetch },
    );
    assert.equal(req2.status, 200);
    assert.equal(((await req2.json()) as { created: boolean }).created, false);

    mode = "conflict";
    const req3 = await handleConversationMessageCreateRoute(
      CONV_ID,
      makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/messages`, {
        method: "POST",
        idempotencyKey: "client-retry-key-42",
        body: JSON.stringify({ content: "Different text", language: "en" }),
      }),
      { fetchFn: mockFetch },
    );
    assert.equal(req3.status, 409);

    assert.deepEqual(seenKeys, [
      "client-retry-key-42",
      "client-retry-key-42",
      "client-retry-key-42",
    ]);

    // Disagreeing header & body Idempotency-Key -> 400
    const mismatchResp = await handleConversationMessageCreateRoute(
      CONV_ID,
      makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/messages`, {
        method: "POST",
        idempotencyKey: "key-a",
        body: JSON.stringify({ content: "Hi", idempotency_key: "key-b" }),
      }),
      { fetchFn: mockFetch },
    );
    assert.equal(mismatchResp.status, 400);
  });
});

describe("Stage 4B.3B Phase 1 — Upstream Error Sanitization & All 7 Route Handler Files", () => {
  it("sanitizes upstream 400, 401, 403, 404, 409, 422, 500, 502, 503, and timeout without leaking details", async () => {
    setupEnv();
    const cases: Array<{
      upstreamStatus: number | "timeout" | "network" | "badjson";
      expectedStatus: number;
    }> = [
      { upstreamStatus: 400, expectedStatus: 400 },
      { upstreamStatus: 401, expectedStatus: 401 },
      { upstreamStatus: 403, expectedStatus: 403 },
      { upstreamStatus: 404, expectedStatus: 404 },
      { upstreamStatus: 409, expectedStatus: 409 },
      { upstreamStatus: 422, expectedStatus: 422 },
      { upstreamStatus: 500, expectedStatus: 502 },
      { upstreamStatus: 502, expectedStatus: 502 },
      { upstreamStatus: 503, expectedStatus: 503 },
      { upstreamStatus: "timeout", expectedStatus: 504 },
      { upstreamStatus: "network", expectedStatus: 502 },
      { upstreamStatus: "badjson", expectedStatus: 502 },
    ];

    for (const c of cases) {
      const resp = await handleConversationDetailRoute(
        CONV_ID,
        makeReq(`http://localhost:3000/api/conversations/${CONV_ID}`),
        {
          fetchFn: async () => {
            if (c.upstreamStatus === "timeout") {
              throw new DOMException("Timed out", "TimeoutError");
            }
            if (c.upstreamStatus === "network") {
              throw new TypeError("ECONNREFUSED 10.0.0.5:8000");
            }
            if (c.upstreamStatus === "badjson") {
              return new Response("<html>502 Bad Gateway</html>", { status: 200 });
            }
            return new Response(
              JSON.stringify({
                detail: `RAW SQL traceback SECRET_TOKEN=${SECRET_JWT}`,
              }),
              { status: c.upstreamStatus },
            );
          },
        },
      );
      assert.equal(
        resp.status,
        c.expectedStatus,
        `Upstream ${String(c.upstreamStatus)} mapped unexpectedly`,
      );
      const text = await resp.text();
      assert.equal(text.includes("RAW SQL traceback"), false);
      assert.equal(text.includes(SECRET_JWT), false);
      assert.equal(text.includes("10.0.0.5"), false);
    }
  });

  it("supports all 7 Next.js BFF route files and all 10 backend endpoint contracts", async () => {
    setupEnv();

    // Verify all GET route handlers exist on their route modules and read-check no connection crash assumptions
    assert.equal(typeof conversationsCollectionRoute.GET, "function");
    assert.equal(typeof conversationsCollectionRoute.POST, "function");
    assert.equal(typeof conversationDetailRoute.GET, "function");
    assert.equal(typeof conversationMessagesRoute.GET, "function");
    assert.equal(typeof conversationMessagesRoute.POST, "function");
    assert.equal(typeof conversationNotesRoute.GET, "function");
    assert.equal(typeof conversationNotesRoute.POST, "function");
    assert.equal(typeof conversationTakeoverRoute.POST, "function");
    assert.equal(typeof conversationReleaseRoute.POST, "function");
    assert.equal(typeof conversationResolveRoute.POST, "function");

    // Test all POST route entrypoints directly via globalThis.fetch stub + NextRequest
    const calls: string[] = [];
    globalThis.fetch = (async (input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      calls.push(`${method} ${url}`);
      if (url.endsWith("/api/conversations") && method === "POST") {
        return new Response(JSON.stringify({ ...SAMPLE_SUMMARY, created: true }), { status: 201 });
      }
      if (url.endsWith("/messages") && method === "POST") {
        return new Response(
          JSON.stringify({
            ...SAMPLE_MESSAGE,
            created: true,
            attributed_operator_id: "op-demo-1",
            attributed_operator_name: "Operations Lead",
          }),
          { status: 201 },
        );
      }
      if (url.endsWith("/notes") && method === "POST") {
        return new Response(JSON.stringify(SAMPLE_NOTE), { status: 201 });
      }
      if (url.endsWith("/takeover")) {
        return new Response(
          JSON.stringify({ ...SAMPLE_SUMMARY, human_takeover: true }),
          { status: 200 },
        );
      }
      if (url.endsWith("/release")) {
        return new Response(JSON.stringify(SAMPLE_SUMMARY), { status: 200 });
      }
      if (url.endsWith("/resolve")) {
        return new Response(
          JSON.stringify({ ...SAMPLE_SUMMARY, status: "resolved" }),
          { status: 200 },
        );
      }
      return new Response("{}", { status: 404 });
    }) as typeof fetch;

    const makeNextReq = (url: string, body?: string) =>
      new NextRequest(
        makeReq(url, {
          method: "POST",
          body,
        }),
      );

    const ctx = { params: Promise.resolve({ conversationId: CONV_ID }) };
    assert.equal(
      (
        await conversationsCollectionRoute.POST(
          makeNextReq(
            "http://localhost:3000/api/conversations",
            JSON.stringify({ ndr_case_id: NDR_ID }),
          ),
        )
      ).status,
      201,
    );
    assert.equal(
      (
        await conversationMessagesRoute.POST(
          makeNextReq(
            `http://localhost:3000/api/conversations/${CONV_ID}/messages`,
            JSON.stringify({ content: "Checking slot" }),
          ),
          ctx,
        )
      ).status,
      201,
    );
    assert.equal(
      (
        await conversationNotesRoute.POST(
          makeNextReq(
            `http://localhost:3000/api/conversations/${CONV_ID}/notes`,
            JSON.stringify({ note: "Team note" }),
          ),
          ctx,
        )
      ).status,
      201,
    );
    assert.equal(
      (
        await conversationTakeoverRoute.POST(
          makeNextReq(`http://localhost:3000/api/conversations/${CONV_ID}/takeover`, "{}"),
          ctx,
        )
      ).status,
      200,
    );
    assert.equal(
      (
        await conversationReleaseRoute.POST(
          makeNextReq(`http://localhost:3000/api/conversations/${CONV_ID}/release`),
          ctx,
        )
      ).status,
      200,
    );
    assert.equal(
      (
        await conversationResolveRoute.POST(
          makeNextReq(`http://localhost:3000/api/conversations/${CONV_ID}/resolve`),
          ctx,
        )
      ).status,
      200,
    );

    // Also test remaining GET handlers through helper (list, detail, messages, notes)
    const getFetch: typeof fetch = async (input) => {
      const url = String(input);
      if (url.includes("/messages")) {
        return new Response(
          JSON.stringify({ items: [SAMPLE_MESSAGE], limit: 100, offset: 0, total: 1, has_more: false }),
          { status: 200 },
        );
      }
      if (url.includes("/notes")) {
        return new Response(
          JSON.stringify({ items: [SAMPLE_NOTE], limit: 100, offset: 0, total: 1, has_more: false }),
          { status: 200 },
        );
      }
      if (url.endsWith(`/api/conversations/${CONV_ID}`)) {
        return new Response(JSON.stringify(SAMPLE_DETAIL), { status: 200 });
      }
      return new Response(
        JSON.stringify({ items: [SAMPLE_SUMMARY], total: 1, page: 1, per_page: 20, total_pages: 1 }),
        { status: 200 },
      );
    };

    assert.equal(
      (
        await handleConversationsListRoute(
          makeReq("http://localhost:3000/api/conversations?status=awaiting_operator&human_takeover=false&awb=DLV800001"),
          { fetchFn: getFetch },
        )
      ).status,
      200,
    );
    assert.equal(
      (
        await handleConversationDetailRoute(
          CONV_ID,
          makeReq(`http://localhost:3000/api/conversations/${CONV_ID}`),
          { fetchFn: getFetch },
        )
      ).status,
      200,
    );
    assert.equal(
      (
        await handleConversationMessagesListRoute(
          CONV_ID,
          makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/messages?limit=50&offset=0`),
          { fetchFn: getFetch },
        )
      ).status,
      200,
    );
    assert.equal(
      (
        await handleConversationNotesListRoute(
          CONV_ID,
          makeReq(`http://localhost:3000/api/conversations/${CONV_ID}/notes?limit=50&offset=0`),
          { fetchFn: getFetch },
        )
      ).status,
      200,
    );

    assert.equal(calls.length, 6);

    // Confirm server helper never logs message bodies, PII, or credentials
    const helperPath = path.resolve(__dirname, "../../../lib/conversations-server.ts");
    const helperSrc = fs.readFileSync(helperPath, "utf8");
    assert.equal(helperSrc.includes("console.log"), false);
    assert.equal(helperSrc.includes("console.error"), false);
    assert.equal(helperSrc.includes("opsApiKey"), false);
    assert.equal(helperSrc.includes("tmsApiKey"), false);
  });
});
