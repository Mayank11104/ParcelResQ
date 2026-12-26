import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { afterEach, describe, it } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { LoginFormContent } from "@/features/auth/login-form";
import { LoginPageView } from "@/features/auth/login-page-view";
import {
  handleAuthenticatedDashboardSummaryRoute,
  handleAuthenticatedNdrDetailRoute,
  handleAuthenticatedNdrListRoute,
} from "@/lib/authenticated-routes";
import {
  DEV_OPERATOR_COOKIE_NAME,
  PROD_OPERATOR_COOKIE_NAME,
  getOperatorCookieName,
  handleOperatorLogin,
  handleOperatorLogout,
  handleOperatorSessionMe,
  requireOperatorSessionForRoute,
} from "@/lib/auth-server";

const ORIGINAL_ENV = {
  NODE_ENV: process.env.NODE_ENV,
  PARCELRESQ_BACKEND_URL: process.env.PARCELRESQ_BACKEND_URL,
  OPS_API_KEY: process.env.OPS_API_KEY,
  DELLIVERY_TMS_API_KEY: process.env.DELLIVERY_TMS_API_KEY,
  PARCELRESQ_APP_ORIGIN: process.env.PARCELRESQ_APP_ORIGIN,
  PARCELRESQ_TRUST_PROXY: process.env.PARCELRESQ_TRUST_PROXY,
};
const ORIGINAL_FETCH = globalThis.fetch;

function restoreEnv() {
  (process.env as Record<string, string | undefined>).NODE_ENV = ORIGINAL_ENV.NODE_ENV;
  for (const key of [
    "PARCELRESQ_BACKEND_URL",
    "OPS_API_KEY",
    "DELLIVERY_TMS_API_KEY",
    "PARCELRESQ_APP_ORIGIN",
    "PARCELRESQ_TRUST_PROXY",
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

const SAMPLE_OPERATOR = {
  authenticated: true,
  operator_id: "op-demo-1",
  username: "ops.lead",
  display_name: "Operations Lead",
  tenant_scope: "tenant:a1b2c3d4...ef12",
};

describe("Operator Cookie Security & Same-Origin Enforcement", () => {
  it("uses Secure __Host- cookie in production and localhost HTTP cookie in development", async () => {
    process.env.PARCELRESQ_BACKEND_URL = "http://127.0.0.1:8000";
    const envObj = process.env as Record<string, string | undefined>;

    const mockFetch: typeof fetch = async () =>
      new Response(
        JSON.stringify({
          access_token: "hdr.payload.sig_secret_jwt",
          token_type: "bearer",
          expires_in: 3600,
          expires_at: "2026-12-25T12:00:00Z",
          operator: SAMPLE_OPERATOR,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );

    // Development mode
    envObj.NODE_ENV = "development";
    assert.equal(getOperatorCookieName(), DEV_OPERATOR_COOKIE_NAME);
    const devReq = new Request("http://localhost:3000/api/auth/login", {
      method: "POST",
      headers: {
        Origin: "http://localhost:3000",
        Host: "localhost:3000",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ username: "ops.lead", password: "test-password" }),
    });
    const devResp = await handleOperatorLogin(devReq, { fetchFn: mockFetch });
    const devCookie = devResp.headers.get("set-cookie") ?? "";
    assert.match(devCookie, new RegExp(`^${DEV_OPERATOR_COOKIE_NAME}=`));
    assert.match(devCookie, /HttpOnly/i);
    assert.match(devCookie, /SameSite=lax/i);
    assert.match(devCookie, /Path=\//i);
    assert.doesNotMatch(devCookie, /; Secure/i);

    // Production mode
    envObj.NODE_ENV = "production";
    assert.equal(getOperatorCookieName(), PROD_OPERATOR_COOKIE_NAME);
    const prodReq = new Request("https://app.parcelresq.example/api/auth/login", {
      method: "POST",
      headers: {
        Origin: "https://app.parcelresq.example",
        Host: "app.parcelresq.example",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ username: "ops.lead", password: "test-password" }),
    });
    const prodResp = await handleOperatorLogin(prodReq, { fetchFn: mockFetch });
    const prodCookie = prodResp.headers.get("set-cookie") ?? "";
    const prodBodyText = await prodResp.text();
    assert.match(prodCookie, new RegExp(`^${PROD_OPERATOR_COOKIE_NAME}=`));
    assert.match(prodCookie, /HttpOnly/i);
    assert.match(prodCookie, /Secure/i);
    assert.match(prodCookie, /SameSite=lax/i);
    assert.match(prodCookie, /Path=\//i);
    // Token NEVER leaks into JSON body
    assert.equal(prodBodyText.includes("hdr.payload.sig_secret_jwt"), false);
    assert.equal(prodBodyText.includes("access_token"), false);
  });

  it("blocks cross-origin POST login and logout attempts with 403", async () => {
    const crossOriginLogin = new Request("http://localhost:3000/api/auth/login", {
      method: "POST",
      headers: {
        Origin: "https://attacker.example",
        Host: "localhost:3000",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ username: "ops.lead", password: "test-password" }),
    });
    const resp = await handleOperatorLogin(crossOriginLogin);
    assert.equal(resp.status, 403);

    const crossOriginLogout = new Request("http://localhost:3000/api/auth/logout", {
      method: "POST",
      headers: {
        Origin: "https://attacker.example",
        Host: "localhost:3000",
      },
    });
    assert.equal((await handleOperatorLogout(crossOriginLogout)).status, 403);
  });

  it("rejects browser login and logout POSTs when BOTH Origin and Referer are missing", async () => {
    process.env.PARCELRESQ_BACKEND_URL = "http://127.0.0.1:8000";

    const noOriginLogin = new Request("http://localhost:3000/api/auth/login", {
      method: "POST",
      headers: {
        Host: "localhost:3000",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ username: "ops.lead", password: "test-password" }),
    });
    const loginResp = await handleOperatorLogin(noOriginLogin);
    assert.equal(loginResp.status, 403);
    assert.equal(((await loginResp.json()) as { code: string }).code, "MISSING_ORIGIN_OR_REFERER");

    const noOriginLogout = new Request("http://localhost:3000/api/auth/logout", {
      method: "POST",
      headers: {
        Host: "localhost:3000",
      },
    });
    const logoutResp = await handleOperatorLogout(noOriginLogout);
    assert.equal(logoutResp.status, 403);
    assert.equal(((await logoutResp.json()) as { code: string }).code, "MISSING_ORIGIN_OR_REFERER");
  });

  it("ignores spoofed X-Forwarded-Host when PARCELRESQ_TRUST_PROXY is unset and validates reverse proxy host+proto when enabled", async () => {
    process.env.PARCELRESQ_BACKEND_URL = "http://127.0.0.1:8000";
    const mockOkFetch: typeof fetch = async () =>
      new Response(
        JSON.stringify({
          access_token: "hdr.payload.sig_proxy_test",
          token_type: "bearer",
          expires_in: 3600,
          expires_at: "2026-12-25T12:00:00Z",
          operator: SAMPLE_OPERATOR,
        }),
        { status: 200 },
      );

    // 1. Without PARCELRESQ_TRUST_PROXY=true, spoofed X-Forwarded-Host MUST NOT bypass Host check
    delete process.env.PARCELRESQ_TRUST_PROXY;
    const spoofedProxyReq = new Request("http://127.0.0.1:3000/api/auth/login", {
      method: "POST",
      headers: {
        Origin: "https://attacker.example",
        "X-Forwarded-Host": "attacker.example",
        "X-Forwarded-Proto": "https",
        Host: "localhost:3000",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ username: "ops.lead", password: "test-password" }),
    });
    assert.equal((await handleOperatorLogin(spoofedProxyReq, { fetchFn: mockOkFetch })).status, 403);

    // 2. With PARCELRESQ_TRUST_PROXY=true, matching X-Forwarded-Host + X-Forwarded-Proto succeeds
    process.env.PARCELRESQ_TRUST_PROXY = "true";
    const validProxiedReq = new Request("http://127.0.0.1:3000/api/auth/login", {
      method: "POST",
      headers: {
        Origin: "https://ops.parcelresq.example",
        Referer: "https://ops.parcelresq.example/login",
        "X-Forwarded-Host": "ops.parcelresq.example",
        "X-Forwarded-Proto": "https",
        Host: "127.0.0.1:3000",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ username: "ops.lead", password: "test-password" }),
    });
    assert.equal((await handleOperatorLogin(validProxiedReq, { fetchFn: mockOkFetch })).status, 200);

    // 3. Downgrade http Origin when X-Forwarded-Proto is https fails closed
    const downgradeReq = new Request("http://127.0.0.1:3000/api/auth/login", {
      method: "POST",
      headers: {
        Origin: "http://ops.parcelresq.example",
        "X-Forwarded-Host": "ops.parcelresq.example",
        "X-Forwarded-Proto": "https",
        Host: "127.0.0.1:3000",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ username: "ops.lead", password: "test-password" }),
    });
    assert.equal((await handleOperatorLogin(downgradeReq, { fetchFn: mockOkFetch })).status, 403);

    // 4. Conflicting X-Forwarded-Host values fail closed
    const conflictingProxyHostReq = new Request("http://127.0.0.1:3000/api/auth/login", {
      method: "POST",
      headers: {
        Origin: "https://ops.parcelresq.example",
        "X-Forwarded-Host": "ops.parcelresq.example, evil.example",
        "X-Forwarded-Proto": "https",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ username: "ops.lead", password: "test-password" }),
    });
    assert.equal((await handleOperatorLogin(conflictingProxyHostReq, { fetchFn: mockOkFetch })).status, 403);

    // 5. Pinned PARCELRESQ_APP_ORIGIN enforces exact public origin & detects mismatched proxy headers
    process.env.PARCELRESQ_APP_ORIGIN = "https://ops.parcelresq.example";
    const mismatchPinnedProxyReq = new Request("http://127.0.0.1:3000/api/auth/login", {
      method: "POST",
      headers: {
        Origin: "https://ops.parcelresq.example",
        "X-Forwarded-Host": "wrong.parcelresq.example",
        "X-Forwarded-Proto": "https",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ username: "ops.lead", password: "test-password" }),
    });
    assert.equal((await handleOperatorLogin(mismatchPinnedProxyReq, { fetchFn: mockOkFetch })).status, 403);
  });
});

describe("Login, Session Verification, Logout & Protected BFF Endpoints", () => {
  it("handles missing credentials, invalid credentials (401), unconfigured auth (503), and unreachable backend (502)", async () => {
    process.env.PARCELRESQ_BACKEND_URL = "http://127.0.0.1:8000";

    const missingReq = new Request("http://localhost:3000/api/auth/login", {
      method: "POST",
      headers: {
        Origin: "http://localhost:3000",
        Host: "localhost:3000",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ username: "  ", password: "" }),
    });
    assert.equal((await handleOperatorLogin(missingReq)).status, 400);

    const makeBadCredReq = () =>
      new Request("http://localhost:3000/api/auth/login", {
        method: "POST",
        headers: {
          Origin: "http://localhost:3000",
          Host: "localhost:3000",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ username: "ops.lead", password: "wrong" }),
      });

    assert.equal(
      (
        await handleOperatorLogin(makeBadCredReq(), {
          fetchFn: async () => new Response(JSON.stringify({ detail: "Invalid" }), { status: 401 }),
        })
      ).status,
      401,
    );

    assert.equal(
      (
        await handleOperatorLogin(makeBadCredReq(), {
          fetchFn: async () => new Response(JSON.stringify({ detail: "Unconfigured" }), { status: 503 }),
        })
      ).status,
      503,
    );

    assert.equal(
      (
        await handleOperatorLogin(makeBadCredReq(), {
          fetchFn: async () => {
            throw new TypeError("ECONNREFUSED");
          },
        })
      ).status,
      502,
    );
  });

  it("clears cookies on logout even when backend is down and reports non-immediate revocation honestly", async () => {
    (process.env as Record<string, string | undefined>).NODE_ENV = "development";
    const req = new Request("http://localhost:3000/api/auth/logout", {
      method: "POST",
      headers: {
        Origin: "http://localhost:3000",
        Host: "localhost:3000",
        Cookie: `${DEV_OPERATOR_COOKIE_NAME}=sample.jwt.value`,
      },
    });

    const resp = await handleOperatorLogout(req, {
      fetchFn: async () => {
        throw new TypeError("Backend offline");
      },
    });
    const body = (await resp.json()) as Record<string, unknown>;
    assert.equal(resp.status, 200);
    assert.equal(body.loggedOut, true);
    assert.equal(body.immediateRevocation, false);
    assert.equal(body.revocationMode, "stateless_expiry");
    assert.equal(body.backendNotified, false);

    const setCookie = resp.headers.get("set-cookie") ?? "";
    assert.match(setCookie, /Max-Age=0/i);
  });

  it("clears expired cookies in /api/auth/me and blocks unauthenticated BFF access", async () => {
    (process.env as Record<string, string | undefined>).NODE_ENV = "development";

    const expiredMeReq = new Request("http://localhost:3000/api/auth/me", {
      headers: { Cookie: `${DEV_OPERATOR_COOKIE_NAME}=expired.jwt.tok` },
    });
    const expiredMeResp = await handleOperatorSessionMe(expiredMeReq, {
      fetchFn: async () => new Response("Expired", { status: 401 }),
    });
    assert.equal(expiredMeResp.status, 401);
    assert.match(expiredMeResp.headers.get("set-cookie") ?? "", /Max-Age=0/i);

    // Unauthenticated BFF session check returns 401 cleanly
    const unauthBff = await requireOperatorSessionForRoute(
      new Request("http://localhost:3000/api/dashboard/summary"),
    );
    assert.ok(unauthBff instanceof Response);
    assert.equal(unauthBff.status, 401);

    // Valid cookie verifies /api/auth/me and returns operator profile without token
    let forwardedBearer: string | null = null;
    const okBff = await requireOperatorSessionForRoute(
      new Request("http://localhost:3000/api/ndr", {
        headers: { Cookie: `${DEV_OPERATOR_COOKIE_NAME}=valid.jwt.tok` },
      }),
      {
        fetchFn: async (_url, init) => {
          forwardedBearer = new Headers(init?.headers).get("Authorization");
          return new Response(JSON.stringify(SAMPLE_OPERATOR), { status: 200 });
        },
      },
    );
    assert.equal(forwardedBearer, "Bearer valid.jwt.tok");
    assert.equal(okBff instanceof Response, false);
    if (!(okBff instanceof Response)) {
      assert.equal(okBff.username, "ops.lead");
    }
  });

  it("requires verified operator session on /api/dashboard/summary, /api/ndr, and /api/ndr/[caseId] while keeping Ops/TMS creds separate", async () => {
    (process.env as Record<string, string | undefined>).NODE_ENV = "development";
    process.env.PARCELRESQ_BACKEND_URL = "http://127.0.0.1:8000";
    process.env.OPS_API_KEY = "server_ops_key_1";
    process.env.DELLIVERY_TMS_API_KEY = "server_tms_key_1";

    const caseId = "11111111-1111-4111-8111-111111111111";
    const calls: Array<{ url: string; auth: string | null; ops: string | null; tms: string | null }> = [];
    const mockFetch: typeof fetch = async (input, init) => {
      const url = String(input);
      const hdrs = new Headers(init?.headers);
      calls.push({
        url,
        auth: hdrs.get("Authorization"),
        ops: hdrs.get("X-Ops-API-Key"),
        tms: hdrs.get("X-TMS-API-Key"),
      });

      if (url.endsWith("/api/auth/me")) {
        if (hdrs.get("Authorization") === "Bearer op_jwt_good") {
          return new Response(JSON.stringify(SAMPLE_OPERATOR), { status: 200 });
        }
        return new Response(JSON.stringify({ detail: "Invalid" }), { status: 401 });
      }
      if (url.includes("/api/dashboard/summary")) {
        return new Response(
          JSON.stringify({
            generated_at: "2026-12-25T10:00:00Z",
            ndr_summary: { total_cases: 0, open_cases: 0, active_recovery_cases: 0, terminal_cases: 0 },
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
            recovery_by_status: [],
            recovery_by_type: [],
            recent_ndrs: [],
            recent_operations: [],
          }),
          { status: 200 },
        );
      }
      if (url.includes(`/api/ndr/${caseId}`)) {
        return new Response(
          JSON.stringify({
            id: caseId,
            ndr_id: "NDR-1",
            awb: "DLV1",
            brand: "B",
            reason_code: "ADDRESS_ISSUE",
            courier_remark: "Remark",
            attempt_no: 1,
            attempted_at: "2026-12-25T10:00:00Z",
            preferred_language: "en",
            ndr_status: "open",
            delivery_status: "NDR",
            payment_mode: "COD",
            cod_amount: 500,
            address_city: "Bengaluru",
            address_pincode: "560038",
            ingestion_source: "polling",
            created_at: "2026-12-25T10:00:00Z",
            updated_at: "2026-12-25T10:00:00Z",
            shipment: {
              id: "22222222-2222-4222-8222-222222222222",
              awb: "DLV1",
              brand: "B",
              delivery_status: "NDR",
              payment_mode: "COD",
              cod_amount: 500,
              customer_display_name: "A***",
              customer_phone_masked: "+91 ******0001",
              address_city: "Bengaluru",
              address_pincode: "560038",
              address_landmark: null,
              items_summary: [],
              next_attempt_date: null,
              next_attempt_slot: null,
              opted_out: false,
              payment_link: null,
              last_synced_at: "2026-12-25T10:00:00Z",
              created_at: "2026-12-25T10:00:00Z",
              updated_at: "2026-12-25T10:00:00Z",
            },
          }),
          { status: 200 },
        );
      }
      return new Response(
        JSON.stringify({ items: [], page: 1, per_page: 20, total: 0, total_pages: 0 }),
        { status: 200 },
      );
    };

    // Without cookie -> 401 before calling Ops backend
    assert.equal(
      (await handleAuthenticatedDashboardSummaryRoute(new Request("http://localhost:3000/api/dashboard/summary"), { fetchFn: mockFetch })).status,
      401,
    );
    assert.equal(
      (await handleAuthenticatedNdrListRoute(new Request("http://localhost:3000/api/ndr"), { fetchFn: mockFetch })).status,
      401,
    );
    assert.equal(
      (await handleAuthenticatedNdrDetailRoute(caseId, new Request(`http://localhost:3000/api/ndr/${caseId}`), { fetchFn: mockFetch })).status,
      401,
    );
    assert.equal(calls.length, 0);

    // Invalid cookie -> 401 and clears cookie
    const badResp = await handleAuthenticatedDashboardSummaryRoute(
      new Request("http://localhost:3000/api/dashboard/summary", {
        headers: { Cookie: `${DEV_OPERATOR_COOKIE_NAME}=bad_jwt` },
      }),
      { fetchFn: mockFetch },
    );
    assert.equal(badResp.status, 401);
    assert.match(badResp.headers.get("set-cookie") ?? "", /Max-Age=0/i);

    // Valid cookie -> /api/auth/me receives Bearer JWT, data routes receive ONLY X-Ops-API-Key & X-TMS-API-Key
    calls.length = 0;
    const okHeaders = { Cookie: `${DEV_OPERATOR_COOKIE_NAME}=op_jwt_good` };
    assert.equal(
      (await handleAuthenticatedDashboardSummaryRoute(new Request("http://localhost:3000/api/dashboard/summary", { headers: okHeaders }), { fetchFn: mockFetch })).status,
      200,
    );
    assert.equal(
      (await handleAuthenticatedNdrListRoute(new Request("http://localhost:3000/api/ndr", { headers: okHeaders }), { fetchFn: mockFetch })).status,
      200,
    );
    assert.equal(
      (await handleAuthenticatedNdrDetailRoute(caseId, new Request(`http://localhost:3000/api/ndr/${caseId}`, { headers: okHeaders }), { fetchFn: mockFetch })).status,
      200,
    );

    const authCalls = calls.filter((c) => c.url.endsWith("/api/auth/me"));
    const opsCalls = calls.filter((c) => !c.url.endsWith("/api/auth/me"));
    assert.equal(authCalls.length, 3);
    assert.equal(opsCalls.length, 3);
    for (const c of opsCalls) {
      assert.equal(c.auth, null);
      assert.equal(c.ops, "server_ops_key_1");
      assert.equal(c.tms, "server_tms_key_1");
    }
  });
});

describe("Login UI, No Fake Auth Flows, and Zero Client Token Storage", () => {
  it("renders accessible login UI without fake OAuth/registration/demo passwords or browser token storage", () => {
    const html = renderToStaticMarkup(
      <LoginPageView
        formSlot={
          <LoginFormContent
            initialNotice="We could not verify your previous session. Please sign in again."
            onSuccessNavigate={() => {}}
          />
        }
      />,
    );

    assert.match(html, /Operator sign in/);
    assert.match(html, /name="username"/);
    assert.match(html, /name="password"/);
    assert.match(html, /aria-label="Show password"/);
    assert.match(html, /aria-pressed="false"/);
    assert.match(html, /We could not verify your previous session/);

    const lower = html.toLowerCase();
    for (const forbidden of [
      "google",
      "microsoft",
      "forgot password",
      "create account",
      "sign up",
      "request otp",
      "remember me",
    ]) {
      assert.equal(lower.includes(forbidden), false, `Forbidden UI element: ${forbidden}`);
    }

    const rootDir = path.resolve(__dirname, "../../..");
    const authFiles = [
      path.join(rootDir, "features/auth/types.ts"),
      path.join(rootDir, "features/auth/login-form.tsx"),
      path.join(rootDir, "features/auth/login-page-view.tsx"),
      path.join(rootDir, "components/layout/header.tsx"),
    ];
    for (const file of authFiles) {
      const src = fs.readFileSync(file, "utf8");
      assert.equal(src.includes("localStorage"), false, file);
      assert.equal(src.includes("sessionStorage"), false, file);
      assert.equal(src.includes("document.cookie"), false, file);
      assert.equal(src.includes("OPS_API_KEY"), false, file);
      assert.equal(src.includes("DELLIVERY_TMS_API_KEY"), false, file);
    }
  });
});
