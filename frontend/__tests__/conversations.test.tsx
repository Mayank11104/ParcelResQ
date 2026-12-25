import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { describe, it } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { ConversationFilters } from "@/features/conversations/components/conversation-filters";
import { ConversationList } from "@/features/conversations/components/conversation-list";
import { ConversationThread } from "@/features/conversations/components/conversation-thread";
import { ShipmentContextPanel } from "@/features/conversations/components/shipment-context-panel";
import { TakeoverControls } from "@/features/conversations/components/takeover-controls";
import { ConversationDetailView } from "@/features/conversations/conversation-detail-view";
import { ConversationsInboxView } from "@/features/conversations/conversations-inbox-view";
import {
  CONVERSATION_FILTER_OPTIONS,
  DEFAULT_CONVERSATION_FILTER_STATE,
  countConversationsByFilter,
  filterConversations,
} from "@/features/conversations/filters";
import {
  getConversationStatusMeta,
  getMessageDeliveryStateLabel,
  getMessageRoleLabel,
  getRecoveryStatusLabel,
} from "@/features/conversations/formatters";
import type {
  ConversationDetail,
  ConversationSummary,
  ConversationsInboxData,
} from "@/features/conversations/types";

const TEST_SUMMARIES: ConversationSummary[] = [
  {
    id: "conv-101",
    awb: "DLV700001",
    customerDisplayName: "A*** S***",
    latestMessagePreview: "Kal afternoon mein delivery bhej dijiye please.",
    status: "awaiting_customer",
    language: "hinglish",
    lastActivityAt: "2026-12-25T05:30:00Z",
    unreadCount: 2,
    needsHumanReview: false,
  },
  {
    id: "conv-102",
    awb: "DLV700002",
    customerDisplayName: "R*** K***",
    latestMessagePreview: "I want to talk to an agent about this parcel.",
    status: "human_takeover",
    language: "en",
    lastActivityAt: "2026-12-25T06:00:00Z",
    unreadCount: 0,
    needsHumanReview: true,
  },
];

const TEST_DETAIL: ConversationDetail = {
  summary: TEST_SUMMARIES[0],
  automationPaused: false,
  messages: [
    {
      id: "m1",
      senderRole: "system",
      senderLabel: "System Activity",
      body: "Automated outreach prepared after failed attempt #2.",
      timestamp: "2026-12-25T05:15:00Z",
      deliveryState: "received",
    },
    {
      id: "m2",
      senderRole: "assistant",
      senderLabel: "ParcelResQ Assistant",
      body: "Namaste A*** S***, aapka parcel delivery ke liye ready hai.",
      timestamp: "2026-12-25T05:16:00Z",
      deliveryState: "sent",
    },
    {
      id: "m3",
      senderRole: "customer",
      senderLabel: "Customer",
      body: "Kal afternoon mein delivery bhej dijiye. <script>alert(1)</script>",
      timestamp: "2026-12-25T05:30:00Z",
      deliveryState: "received",
    },
    {
      id: "m4",
      senderRole: "operator",
      senderLabel: "Support Agent",
      body: "Noted! Checking next afternoon slot.",
      timestamp: "2026-12-25T05:35:00Z",
      deliveryState: "sending",
    },
  ],
  internalNotes: [
    {
      id: "n1",
      authorLabel: "Ops Lead",
      body: "Verified pincode serviceability before afternoon slot check. <img src=x onerror=alert(2)>",
      createdAt: "2026-12-25T05:36:00Z",
    },
  ],
  shipmentContext: {
    awb: "DLV700001",
    deliveryStatus: "NDR",
    ndrReasonCode: "COD_NOT_READY",
    attemptNumber: 2,
    paymentMode: "COD",
    codAmount: 1499,
    city: "Bengaluru",
    pincode: "560038",
    recoveryStatus: "unknown_pending_reconciliation",
    customerContactMasked: "+91 ******4321",
    addressSummaryMasked: "Indiranagar Area, Bengaluru",
    ndrCaseId: "11111111-1111-4111-8111-111111111111",
  },
};

describe("Conversations filters and formatters", () => {
  it("exposes all six supported operator filter tabs with business labels", () => {
    assert.deepEqual(
      CONVERSATION_FILTER_OPTIONS.map((item) => item.key),
      [
        "all",
        "awaiting_customer",
        "needs_attention",
        "active",
        "resolved",
        "human_takeover",
      ],
    );

    assert.equal(getConversationStatusMeta("awaiting_customer").label, "Awaiting Customer");
    assert.equal(getConversationStatusMeta("needs_attention").label, "Needs Attention");
    assert.equal(getConversationStatusMeta("human_takeover").label, "Human Takeover");
    assert.equal(getRecoveryStatusLabel("unknown_pending_reconciliation"), "Awaiting Confirmation");
    assert.equal(getMessageRoleLabel("assistant"), "Automated Assistant");
  });

  it("never exposes synthetic read-receipt labels", () => {
    assert.equal(getMessageDeliveryStateLabel("sending"), "Sending");
    assert.equal(getMessageDeliveryStateLabel("sent"), "Sent");
    assert.equal(getMessageDeliveryStateLabel("failed"), "Not Sent");
    assert.equal(getMessageDeliveryStateLabel("received"), null);
  });

  it("filters conversation summaries by status and AWB or masked customer name", () => {
    assert.equal(filterConversations(TEST_SUMMARIES, DEFAULT_CONVERSATION_FILTER_STATE).length, 2);
    assert.equal(countConversationsByFilter(TEST_SUMMARIES, "human_takeover"), 1);

    const byStatus = filterConversations(TEST_SUMMARIES, {
      status: "human_takeover",
      searchQuery: "",
    });
    assert.equal(byStatus.length, 1);
    assert.equal(byStatus[0]?.id, "conv-102");

    const byAwb = filterConversations(TEST_SUMMARIES, {
      status: "all",
      searchQuery: "dlv700001",
    });
    assert.equal(byAwb.length, 1);
    assert.equal(byAwb[0]?.id, "conv-101");

    const byName = filterConversations(TEST_SUMMARIES, {
      status: "all",
      searchQuery: "r***",
    });
    assert.equal(byName.length, 1);
    assert.equal(byName[0]?.id, "conv-102");
  });
});

describe("Operator Conversations Inbox live safe defaults", () => {
  it("renders an honest unavailable state with zero fabricated conversations or PII", () => {
    const html = renderToStaticMarkup(<ConversationsInboxView />);

    assert.match(html, /Messaging Not Connected/);
    assert.match(html, /Customer conversations unavailable/);
    assert.match(html, /Conversation view is unavailable/);
    assert.doesNotMatch(html, /DLV\d+/);
    assert.doesNotMatch(html, /\+91/);

    const forbiddenJargon = [
      "GET /api",
      "POST /api",
      "FastAPI",
      "PostgreSQL",
      "OPS_API_KEY",
      "DELLIVERY_TMS_API_KEY",
      "CUSTOMER_NOT_REACHABLE",
      "UNKNOWN_PENDING_RECONCILIATION",
      "Stage 4",
      "tms_operations",
    ];
    for (const term of forbiddenJargon) {
      assert.equal(html.includes(term), false, `Unexpected technical text: ${term}`);
    }
  });

  it("renders all operator mutation controls strictly disabled on live views", () => {
    const html = renderToStaticMarkup(<TakeoverControls internalNotes={[]} hasConversation={false} />);

    assert.match(html, /<button[^>]*disabled=""[^>]*>Take Over Conversation<\/button>/);
    assert.match(html, /<button[^>]*disabled=""[^>]*>Return to Automated Replies<\/button>/);
    assert.match(html, /<button[^>]*disabled=""[^>]*>Mark Resolved<\/button>/);
    assert.match(html, /<textarea[^>]*id="operator-reply-composer"[^>]*disabled=""/);
    assert.match(html, /<button[^>]*disabled=""[^>]*>[\s\S]*Send Operator Reply[\s\S]*<\/button>/);
    assert.match(html, /<textarea[^>]*id="operator-internal-note"[^>]*disabled=""/);
    assert.match(html, /<button[^>]*disabled=""[^>]*>Add Internal Note<\/button>/);
  });

  it("renders safe unavailable detail page with escaped conversation reference", () => {
    const html = renderToStaticMarkup(
      <ConversationDetailView conversationId="<script>alert(1)</script>" />,
    );

    assert.match(html, /Back to Conversations/);
    assert.match(html, /Conversation view is unavailable/);
    assert.equal(html.includes("<script>alert(1)</script>"), false);
    assert.match(html, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/);
  });
});

describe("Operator Inbox isolated fixture layout, roles, masking, and XSS escaping", () => {
  it("renders loading and empty list states cleanly", () => {
    const loadingHtml = renderToStaticMarkup(
      <ConversationList
        status="loading"
        conversations={[]}
        selectedId={null}
        hasActiveFilters={false}
      />,
    );
    assert.match(loadingHtml, /Loading conversations/);

    const emptyHtml = renderToStaticMarkup(
      <ConversationList
        status="empty"
        conversations={[]}
        selectedId={null}
        hasActiveFilters={false}
      />,
    );
    assert.match(emptyHtml, /No conversations yet/);

    const filteredEmptyHtml = renderToStaticMarkup(
      <ConversationList
        status="ready"
        conversations={[]}
        selectedId={null}
        hasActiveFilters={true}
      />,
    );
    assert.match(filteredEmptyHtml, /No matching conversations/);
  });

  it("renders all four message roles, escaped XSS payloads, masked parcel context, and isolated notes", () => {
    const fixtureData: ConversationsInboxData = {
      status: "ready",
      conversations: TEST_SUMMARIES,
      selectedConversation: TEST_DETAIL,
    };

    const html = renderToStaticMarkup(
      <ConversationsInboxView
        initialData={fixtureData}
        detailsById={{ "conv-101": TEST_DETAIL }}
      />,
    );

    assert.match(html, /2 Active Queue/);
    assert.match(html, /2 unread/);
    assert.match(html, /data-sender-role="system"/);
    assert.match(html, /data-sender-role="assistant"/);
    assert.match(html, /data-sender-role="customer"/);
    assert.match(html, /data-sender-role="operator"/);
    assert.match(html, /aria-live="polite"/);
    assert.match(html, /Sending/);
    assert.match(html, /Sent/);
    assert.doesNotMatch(html, /• Read</);

    // Masked PII & business labels in Shipment Context
    assert.match(html, /DLV700001/);
    assert.match(html, /Cash on Delivery \(COD\) · ₹1,499/);
    assert.match(html, /Bengaluru, 560038/);
    assert.match(html, /Awaiting Confirmation/);
    assert.match(html, /\+91 \*\*\*\*\*\*4321/);
    assert.match(html, /Indiranagar Area, Bengaluru/);
    assert.match(html, /\/ndr\/11111111-1111-4111-8111-111111111111/);

    // Internal notes separation & XSS escaping
    assert.match(html, /Internal Only — Never Sent to Customer/);
    assert.match(html, /Ops Lead/);
    assert.equal(html.includes("<script>alert(1)</script>"), false);
    assert.equal(html.includes("<img src=x onerror=alert(2)>"), false);
    assert.match(html, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/);
    assert.match(html, /&lt;img src=x onerror=alert\(2\)&gt;/);
  });

  it("renders conversation filters and individual presentational components cleanly", () => {
    const filtersHtml = renderToStaticMarkup(
      <ConversationFilters
        filters={DEFAULT_CONVERSATION_FILTER_STATE}
        conversations={TEST_SUMMARIES}
        hasLoadedConversations={true}
        onStatusChange={() => {}}
        onSearchChange={() => {}}
        onReset={() => {}}
      />,
    );
    assert.match(filtersHtml, /All Conversations/);
    assert.match(filtersHtml, /Human Takeover/);

    const threadHtml = renderToStaticMarkup(
      <ConversationThread status="loading" conversation={null} />,
    );
    assert.match(threadHtml, /animate-pulse/);

    const contextHtml = renderToStaticMarkup(
      <ShipmentContextPanel context={null} />,
    );
    assert.match(contextHtml, /Open Delivery Issues/);
  });

  it("contains zero backend secrets or dangerouslySetInnerHTML in conversations feature code", () => {
    const rootDir = path.resolve(__dirname, "../../..");
    const filesToCheck = [
      path.join(rootDir, "features/conversations/types.ts"),
      path.join(rootDir, "features/conversations/filters.ts"),
      path.join(rootDir, "features/conversations/formatters.ts"),
      path.join(rootDir, "features/conversations/conversations-inbox-view.tsx"),
      path.join(rootDir, "features/conversations/conversation-detail-view.tsx"),
    ];

    for (const filePath of filesToCheck) {
      const content = fs.readFileSync(filePath, "utf8");
      assert.equal(content.includes("dangerouslySetInnerHTML"), false, filePath);
      assert.equal(content.includes("OPS_API_KEY"), false, filePath);
      assert.equal(content.includes("DELLIVERY_TMS_API_KEY"), false, filePath);
    }
  });
});
