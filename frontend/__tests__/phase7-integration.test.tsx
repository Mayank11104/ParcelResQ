import assert from "node:assert/strict";
import { describe, it } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { CustomerChatView } from "@/features/chat/customer-chat-view";
import { proxyOpsRequest, validateUuidParam } from "@/lib/ops-api-server";

describe("Phase 7 customer chat preview vs live session isolation", () => {
  it("renders visual preview mode with zero access-code gate and explicit preview banner", () => {
    const html = renderToStaticMarkup(
      <CustomerChatView
        conversationId="session-preview"
        previewMode
        enableSessionGate={false}
        initialData={{
          status: "ready",
          language: "en",
          shipment: {
            referenceCode: "SAMPLE #***0000 (Preview)",
            cityAndPincode: "Mumbai · 400001",
            paymentSummary: "Cash on Delivery (Sample)",
            deliverySummary: "Sample status",
          },
          messages: [],
        }}
      />,
    );
    assert.ok(html.includes('data-preview-mode="true"'));
    assert.ok(html.includes("Visual Preview Mode"));
    assert.ok(!html.includes("Enter your secure access code"));
    assert.ok(!html.includes("Paste access code"));
  });

  it("renders live session access-code gate when enableSessionGate is true without previewMode", () => {
    const html = renderToStaticMarkup(
      <CustomerChatView
        conversationId="11111111-1111-1111-1111-111111111111"
        enableSessionGate
      />,
    );
    assert.ok(html.includes('data-preview-mode="false"'));
    assert.ok(html.includes("Open secure delivery chat"));
    assert.ok(html.includes("Paste access code"));
  });
});

describe("Phase 7 Ops BFF proxy authentication, CSRF, and validation guards", () => {
  it("rejects unauthenticated GET requests cleanly with 401 and no-store", async () => {
    const req = new Request("http://localhost:3000/api/analytics/summary", {
      method: "GET",
    });
    const res = await proxyOpsRequest(req, "/api/analytics/summary", {
      method: "GET",
    });
    assert.equal(res.status, 401);
    assert.match(res.headers.get("cache-control") ?? "", /no-store/);
  });

  it("rejects cross-origin POST requests lacking Origin/Referer with 403", async () => {
    const req = new Request("http://localhost:3000/api/automation/controls/pause", {
      method: "POST",
      headers: { host: "localhost:3000" },
    });
    const res = await proxyOpsRequest(req, "/api/automation/controls/pause", {
      method: "POST",
    });
    assert.equal(res.status, 403);
  });

  it("rejects invalid UUID parameters with 400", () => {
    const bad = validateUuidParam("not-a-uuid");
    assert.ok(bad !== null);
    assert.equal(bad.status, 400);
    assert.equal(
      validateUuidParam("11111111-1111-4111-8111-111111111111"),
      null,
    );
  });
});
