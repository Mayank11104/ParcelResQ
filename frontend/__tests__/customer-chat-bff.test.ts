import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  DEV_CUSTOMER_COOKIE_NAME,
  handleCustomerConfirmPost,
  handleCustomerConversationGet,
  handleCustomerMessagePost,
  handleCustomerSessionExchange,
  handleCustomerSessionRevoke,
} from "@/lib/customer-chat-server";

const SAMPLE_TOKEN = "a".repeat(44);
const SAMPLE_ORIGIN = "http://localhost:3000";

function makeJsonRequest(
  url: string,
  method: string,
  body?: unknown,
  headers?: Record<string, string>,
): Request {
  return new Request(url, {
    method,
    headers: {
      "Content-Type": "application/json",
      Origin: SAMPLE_ORIGIN,
      Host: "localhost:3000",
      ...headers,
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
}

describe("Customer chat BFF security invariants", () => {
  it("exchanges opaque token into HttpOnly cookie without returning raw token in JSON", async () => {
    const mockFetch: typeof fetch = async (input, init) => {
      assert.equal(String(input).endsWith("/api/customer/session"), true);
      assert.equal(init?.redirect, "error");
      return new Response(
        JSON.stringify({
          status: "awaiting_customer",
          workflow_stage: "initial",
          preferred_language: "en",
          human_takeover: false,
          expires_at: "2026-12-27T12:00:00Z",
          shipment: {
            reference_code: "Ref #***1234",
            city_and_pincode: "Bengaluru · 560038",
            payment_summary: "Cash on Delivery (₹799)",
            delivery_summary: "Delivery attempt unsuccessful",
          },
          pending_confirmation: null,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    };

    const resp = await handleCustomerSessionExchange(
      makeJsonRequest("http://localhost:3000/api/customer/session", "POST", {
        token: SAMPLE_TOKEN,
      }),
      mockFetch,
    );
    assert.equal(resp.status, 200);
    assert.equal(resp.headers.get("cache-control"), "no-store");
    const setCookie = resp.headers.get("set-cookie") ?? "";
    assert.match(setCookie, new RegExp(`${DEV_CUSTOMER_COOKIE_NAME}=`));
    assert.match(setCookie, /HttpOnly/i);
    assert.match(setCookie, /SameSite=lax/i);
    const bodyText = await resp.text();
    assert.equal(bodyText.includes(SAMPLE_TOKEN), false);
  });

  it("rejects missing Origin/Referer on POST/DELETE routes with 403", async () => {
    const noOriginReq = new Request("http://localhost:3000/api/customer/messages", {
      method: "POST",
      headers: { "Content-Type": "application/json", Host: "localhost:3000" },
      body: JSON.stringify({ content: "hi" }),
    });
    const r1 = await handleCustomerMessagePost(noOriginReq);
    assert.equal(r1.status, 403);

    const noOriginRev = new Request("http://localhost:3000/api/customer/session", {
      method: "DELETE",
      headers: { Host: "localhost:3000" },
    });
    assert.equal((await handleCustomerSessionRevoke(noOriginRev)).status, 403);
  });

  it("clears cookie on 401 and rejects oversized customer message locally", async () => {
    const mock401: typeof fetch = async () =>
      new Response(JSON.stringify({ detail: "Session expired or invalid" }), {
        status: 401,
      });

    const getResp = await handleCustomerConversationGet(
      new Request("http://localhost:3000/api/customer/conversation", {
        method: "GET",
        headers: { Cookie: `${DEV_CUSTOMER_COOKIE_NAME}=${SAMPLE_TOKEN}` },
      }),
      mock401,
    );
    assert.equal(getResp.status, 401);
    assert.match(getResp.headers.get("set-cookie") ?? "", /Max-Age=0/i);

    const bigResp = await handleCustomerMessagePost(
      makeJsonRequest(
        "http://localhost:3000/api/customer/messages",
        "POST",
        { content: "x".repeat(2001) },
        { Cookie: `${DEV_CUSTOMER_COOKIE_NAME}=${SAMPLE_TOKEN}` },
      ),
    );
    assert.equal(bigResp.status, 422);
  });

  it("strips unauthorized fields before forwarding confirmation to backend", async () => {
    let forwardedBody: Record<string, unknown> = {};
    const mockOk: typeof fetch = async (_input, init) => {
      forwardedBody = JSON.parse(String(init?.body ?? "{}"));
      return new Response(
        JSON.stringify({
          outcome: "confirmed",
          message: "Confirmed",
          workflow_stage: "completed_recovery",
          payment_link: null,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    };

    const resp = await handleCustomerConfirmPost(
      makeJsonRequest(
        "http://localhost:3000/api/customer/confirm",
        "POST",
        {
          action_type: "prepaid",
          expected_action_version: 1,
          expected_action_fingerprint: "f".repeat(64),
          expected_state_version: 1,
          canonical_payload: { mode: "prepaid" },
          tms_key_hash: "forged-tenant",
          conversation_id: "forged-conv",
        },
        { Cookie: `${DEV_CUSTOMER_COOKIE_NAME}=${SAMPLE_TOKEN}` },
      ),
      mockOk,
    );
    assert.equal(resp.status, 200);
    assert.equal("tms_key_hash" in forwardedBody, false);
    assert.equal("conversation_id" in forwardedBody, false);
  });
});
