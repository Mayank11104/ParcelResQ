import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { describe, it } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { ConversationFilters } from "@/features/conversations/components/conversation-filters";
import { ConversationList } from "@/features/conversations/components/conversation-list";
import { ConversationPagination } from "@/features/conversations/components/conversation-pagination";
import { ConversationThread } from "@/features/conversations/components/conversation-thread";
import { ShipmentContextPanel } from "@/features/conversations/components/shipment-context-panel";
import { TakeoverControls } from "@/features/conversations/components/takeover-controls";
import { ConversationDetailView } from "@/features/conversations/conversation-detail-view";
import {
  ConversationsInboxView,
  resolveInboxViewStatus,
} from "@/features/conversations/conversations-inbox-view";
import {
  CONVERSATION_FILTER_OPTIONS,
  DEFAULT_CONVERSATION_FILTER_STATE,
  countConversationsByFilter,
  filterConversationsExact,
} from "@/features/conversations/filters";
import {
  getConversationStatusMeta,
  getMessageDeliveryStateLabel,
  getMessageRoleLabel,
  getOptOutStatusMeta,
  getTakeoverStatusMeta,
} from "@/features/conversations/formatters";
import type {
  ConversationSummary,
  ConversationThreadBundle,
  ConversationsInboxData,
} from "@/features/conversations/types";

const CONV_1_ID = "11111111-1111-4111-8111-111111111111";
const CONV_2_ID = "22222222-2222-4222-8222-222222222222";
const NDR_1_ID = "33333333-3333-4333-8333-333333333333";
const NDR_2_ID = "44444444-4444-4444-8444-444444444444";
const SHIP_1_ID = "55555555-5555-4555-8555-555555555555";
const SHIP_2_ID = "66666666-6666-4666-8666-666666666666";

const TEST_SUMMARIES: ConversationSummary[] = [
  {
    id: CONV_1_ID,
    ndr_case_id: NDR_1_ID,
    shipment_id: SHIP_1_ID,
    awb: "DLV700001",
    status: "awaiting_customer",
    human_takeover: false,
    assigned_operator: null,
    taken_over_at: null,
    preferred_language: "hinglish",
    unread_operator_count: 2,
    last_message_preview: "Kal afternoon mein delivery bhej dijiye please.",
    last_message_at: "2026-12-25T05:30:00Z",
    resolved_at: null,
    created_at: "2026-12-25T05:10:00Z",
    updated_at: "2026-12-25T05:30:00Z",
  },
  {
    id: CONV_2_ID,
    ndr_case_id: NDR_2_ID,
    shipment_id: SHIP_2_ID,
    awb: "DLV700002",
    status: "awaiting_operator",
    human_takeover: true,
    assigned_operator: "Ops Lead",
    taken_over_at: "2026-12-25T05:55:00Z",
    preferred_language: "en",
    unread_operator_count: 0,
    last_message_preview: "I want to talk to an agent about this parcel.",
    last_message_at: "2026-12-25T06:00:00Z",
    resolved_at: null,
    created_at: "2026-12-25T05:45:00Z",
    updated_at: "2026-12-25T06:00:00Z",
  },
];

const TEST_DETAIL: ConversationThreadBundle = {
  detail: {
    ...TEST_SUMMARIES[0],
    shipment_context: {
      awb: "DLV700001",
      delivery_status: "NDR",
      ndr_reason_code: "COD_NOT_READY",
      attempt_no: 2,
      payment_mode: "COD",
      cod_amount: 1499,
      customer_display_name: "A*** S***",
      customer_phone_masked: "+91 ******4321",
      address_city: "Bengaluru",
      address_pincode: "560038",
      opted_out: false,
    },
  },
  messages: [
    {
      id: "m1",
      conversation_id: CONV_1_ID,
      sender_role: "system",
      content: "Automated outreach prepared after failed attempt #2.",
      language: "en",
      delivery_state: "received",
      idempotency_key: null,
      created_at: "2026-12-25T05:15:00Z",
      updated_at: "2026-12-25T05:15:00Z",
    },
    {
      id: "m2",
      conversation_id: CONV_1_ID,
      sender_role: "assistant",
      content: "Namaste A*** S***, aapka parcel delivery ke liye ready hai.",
      language: "hinglish",
      delivery_state: "sent",
      idempotency_key: null,
      created_at: "2026-12-25T05:16:00Z",
      updated_at: "2026-12-25T05:16:00Z",
    },
    {
      id: "m3",
      conversation_id: CONV_1_ID,
      sender_role: "customer",
      content: "Kal afternoon mein delivery bhej dijiye. <script>alert(1)</script>",
      language: "hinglish",
      delivery_state: "received",
      idempotency_key: null,
      created_at: "2026-12-25T05:30:00Z",
      updated_at: "2026-12-25T05:30:00Z",
    },
    {
      id: "m4",
      conversation_id: CONV_1_ID,
      sender_role: "operator",
      content: "Noted! Checking next afternoon slot.",
      language: "en",
      delivery_state: "sending",
      idempotency_key: "op-msg-1",
      created_at: "2026-12-25T05:35:00Z",
      updated_at: "2026-12-25T05:35:00Z",
    },
  ],
  internal_notes: [
    {
      id: "n1",
      conversation_id: CONV_1_ID,
      author_label: "Ops Lead",
      note: "Verified pincode serviceability before afternoon slot check. <img src=x onerror=alert(2)>",
      created_at: "2026-12-25T05:36:00Z",
      updated_at: "2026-12-25T05:36:00Z",
    },
  ],
};

describe("Conversations filters and formatters", () => {
  it("exposes all six supported operator filter tabs with business labels", () => {
    assert.deepEqual(
      CONVERSATION_FILTER_OPTIONS.map((item) => item.key),
      [
        "all",
        "active",
        "awaiting_operator",
        "awaiting_customer",
        "human_takeover",
        "resolved",
      ],
    );

    assert.equal(getConversationStatusMeta("awaiting_customer").label, "Awaiting Customer");
    assert.equal(getConversationStatusMeta("awaiting_operator").label, "Needs Attention");
    assert.equal(getTakeoverStatusMeta(true, "Ops Lead").detailLabel, "Assigned to Ops Lead");
    assert.equal(getOptOutStatusMeta(true).label, "Opted Out of Outreach");
    assert.equal(getMessageRoleLabel("assistant"), "Automated Assistant");
  });

  it("never exposes synthetic read-receipt labels", () => {
    assert.equal(getMessageDeliveryStateLabel("sending"), "Sending");
    assert.equal(getMessageDeliveryStateLabel("sent"), "Sent");
    assert.equal(getMessageDeliveryStateLabel("failed"), "Not Sent");
    assert.equal(getMessageDeliveryStateLabel("received"), null);
  });

  it("filters conversation summaries by status, human_takeover boolean, and exact AWB match", () => {
    assert.equal(
      filterConversationsExact(TEST_SUMMARIES, DEFAULT_CONVERSATION_FILTER_STATE).length,
      2,
    );
    assert.equal(countConversationsByFilter(TEST_SUMMARIES, "human_takeover"), 1);

    const byTakeover = filterConversationsExact(TEST_SUMMARIES, {
      filter: "human_takeover",
      awb: "",
    });
    assert.equal(byTakeover.length, 1);
    assert.equal(byTakeover[0]?.id, CONV_2_ID);

    const byExactAwb = filterConversationsExact(TEST_SUMMARIES, {
      filter: "all",
      awb: " dlv700001 ",
    });
    assert.equal(byExactAwb.length, 1);
    assert.equal(byExactAwb[0]?.id, CONV_1_ID);

    // Partial AWB must NOT match (exact match semantics)
    const partialAwb = filterConversationsExact(TEST_SUMMARIES, {
      filter: "all",
      awb: "DLV7000",
    });
    assert.equal(partialAwb.length, 0);
  });
});

describe("Stage 4B.3B Phase 3 — Inbox States, Pagination, Auth & Error Handling", () => {
  it("resolves loading, unavailable, empty, and ready statuses cleanly without false empty states", () => {
    assert.equal(
      resolveInboxViewStatus({ isLoading: true, data: null }),
      "loading",
    );
    assert.equal(
      resolveInboxViewStatus({ isLoading: false, data: null }),
      "unavailable",
    );
    assert.equal(
      resolveInboxViewStatus({
        isLoading: false,
        data: { items: [], total: 0, page: 1, per_page: 20, total_pages: 0 },
      }),
      "empty",
    );
    assert.equal(
      resolveInboxViewStatus({
        isLoading: false,
        data: { items: TEST_SUMMARIES, total: 2, page: 1, per_page: 20, total_pages: 1 },
      }),
      "ready",
    );
  });

  it("renders unavailable, session-expired (401), loading, empty, filtered empty, and paginated states cleanly", () => {
    const unavailableHtml = renderToStaticMarkup(
      <ConversationsInboxView
        initialData={{
          status: "unavailable",
          conversations: [],
          selectedConversation: null,
          statusMessage: "Conversation service is temporarily unavailable.",
        }}
      />,
    );
    assert.match(unavailableHtml, /Customer conversations unavailable/);
    assert.doesNotMatch(unavailableHtml, /DLV\d+/);
    assert.doesNotMatch(unavailableHtml, /\+91/);

    const sessionExpiredList = renderToStaticMarkup(
      <ConversationList
        status="unavailable"
        conversations={[]}
        selectedId={null}
        hasActiveFilters={false}
        statusMessage="Your operator session has expired. Please sign in again."
        requiresSignIn={true}
      />,
    );
    assert.match(sessionExpiredList, /Sign in again/);
    assert.match(sessionExpiredList, /href="\/login"/);
    assert.doesNotMatch(sessionExpiredList, /No conversations yet/);

    const retryList = renderToStaticMarkup(
      <ConversationList
        status="unavailable"
        conversations={[]}
        selectedId={null}
        hasActiveFilters={false}
        statusMessage="Temporary connection failure."
        onRetry={() => {}}
      />,
    );
    assert.match(retryList, /Try Again/);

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

    const paginationHtml = renderToStaticMarkup(
      <ConversationPagination
        page={1}
        perPage={20}
        total={45}
        totalPages={3}
        onPageChange={() => {}}
      />,
    );
    assert.match(paginationHtml, /Showing/);
    assert.match(paginationHtml, /1–20/);
    assert.match(paginationHtml, /45/);
    assert.match(paginationHtml, /Previous/);
    assert.match(paginationHtml, /Next/);
  });

  it("renders all operator mutation controls strictly disabled in Phase 3", () => {
    const html = renderToStaticMarkup(
      <TakeoverControls internalNotes={[]} hasConversation={true} />,
    );

    assert.match(html, /<button[^>]*disabled=""[^>]*>Take Over Conversation<\/button>/);
    assert.match(html, /<button[^>]*disabled=""[^>]*>Return to Automated Replies<\/button>/);
    assert.match(html, /<button[^>]*disabled=""[^>]*>Mark Resolved<\/button>/);
    assert.match(html, /<textarea[^>]*id="operator-reply-composer"[^>]*disabled=""/);
    assert.match(html, /<button[^>]*disabled=""[^>]*>[\s\S]*Send Operator Reply[\s\S]*<\/button>/);
    assert.match(html, /<textarea[^>]*id="operator-internal-note"[^>]*disabled=""/);
    assert.match(html, /<button[^>]*disabled=""[^>]*>Add Internal Note<\/button>/);
  });

  it("rejects invalid UUID route parameter safely and escapes XSS reference", () => {
    const html = renderToStaticMarkup(
      <ConversationDetailView conversationId="<script>alert(1)</script>" />,
    );

    assert.match(html, /Back to Conversations/);
    assert.match(html, /Conversation view is unavailable/);
    assert.match(html, /selected conversation identifier is invalid/);
    assert.equal(html.includes("<script>alert(1)</script>"), false);
    assert.match(html, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/);
  });
});

describe("Stage 4B.3B Phase 3 — Detail Transcript, Notes Separation, Nullable Context & Load More", () => {
  it("renders all four message roles, escaped XSS payloads, masked parcel context, and isolated notes", () => {
    const fixtureData: ConversationsInboxData = {
      status: "ready",
      conversations: TEST_SUMMARIES,
      selectedConversation: TEST_DETAIL,
    };

    const html = renderToStaticMarkup(
      <ConversationsInboxView
        initialData={fixtureData}
        detailsById={{ [CONV_1_ID]: TEST_DETAIL }}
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
    assert.match(html, /Reachable for Updates/);
    assert.match(html, /A\*\*\* S\*\*\*/);
    assert.match(html, /\+91 \*\*\*\*\*\*4321/);
    assert.match(html, /\/ndr\/33333333-3333-4333-8333-333333333333/);

    // Explicit internal notes separation heading & badge + XSS escaping
    assert.match(html, /Internal Notes — Not Visible to Customer/);
    assert.match(html, /Internal Only — Never Sent to Customer/);
    assert.match(html, /Ops Lead/);
    assert.equal(html.includes("<script>alert(1)</script>"), false);
    assert.equal(html.includes("<img src=x onerror=alert(2)>"), false);
    assert.match(html, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/);
    assert.match(html, /&lt;img src=x onerror=alert\(2\)&gt;/);
  });

  it("handles null shipment_context, nullable NDR fields, and Load More pagination explicitly", () => {
    const nullContextDetail: ConversationThreadBundle = {
      detail: {
        ...TEST_SUMMARIES[0],
        ndr_case_id: null,
        shipment_context: null,
      },
      messages: TEST_DETAIL.messages,
      internal_notes: TEST_DETAIL.internal_notes,
    };

    const nullContextHtml = renderToStaticMarkup(
      <ConversationDetailView
        conversationId={CONV_1_ID}
        status="ready"
        conversation={nullContextDetail}
      />,
    );
    assert.match(nullContextHtml, /Parcel details are unavailable for this conversation/);
    assert.match(nullContextHtml, /href="\/ndr"/);

    const nullableFieldsHtml = renderToStaticMarkup(
      <ShipmentContextPanel
        context={{
          awb: "DLV700099",
          delivery_status: "NDR",
          ndr_reason_code: null,
          attempt_no: null,
          payment_mode: "PREPAID",
          cod_amount: 0,
          customer_display_name: "K*** V***",
          customer_phone_masked: "+91 ******1100",
          address_city: "Chennai",
          address_pincode: "600001",
          opted_out: true,
        }}
        ndrCaseId={null}
      />,
    );
    assert.match(nullableFieldsHtml, /Attempt not recorded/);
    assert.match(nullableFieldsHtml, /Reason not available/);
    assert.match(nullableFieldsHtml, /Opted Out of Outreach/);

    const paginatedThreadHtml = renderToStaticMarkup(
      <ConversationThread
        status="ready"
        conversation={TEST_DETAIL}
        messagesTotal={105}
        hasMoreMessages={true}
        onLoadMoreMessages={() => {}}
      />,
    );
    assert.match(paginatedThreadHtml, /Showing 4 of 105 messages/);
    assert.match(paginatedThreadHtml, /Load More Messages/);

    const paginatedNotesHtml = renderToStaticMarkup(
      <TakeoverControls
        internalNotes={TEST_DETAIL.internal_notes}
        hasConversation={true}
        notesTotal={12}
        hasMoreNotes={true}
        onLoadMoreNotes={() => {}}
      />,
    );
    assert.match(paginatedNotesHtml, /Showing 1 of 12 internal notes/);
    assert.match(paginatedNotesHtml, /Load More Notes/);

    // Verify internal notes NEVER appear inside ConversationThread markup
    const isolatedThreadHtml = renderToStaticMarkup(
      <ConversationThread status="ready" conversation={TEST_DETAIL} />,
    );
    assert.equal(isolatedThreadHtml.includes("Verified pincode serviceability"), false);
  });

  it("renders Exact AWB Search filters without developer jargon or forbidden storage", () => {
    const filtersHtml = renderToStaticMarkup(
      <ConversationFilters
        filters={DEFAULT_CONVERSATION_FILTER_STATE}
        conversations={TEST_SUMMARIES}
        showFilterCounts={true}
        onApplyFilters={() => {}}
        onResetFilters={() => {}}
      />,
    );
    assert.match(filtersHtml, /Exact AWB Search/);
    assert.match(filtersHtml, /All Conversations/);
    assert.match(filtersHtml, /Human Takeover/);
    assert.match(filtersHtml, /Exact AWB match only/);

    const forbiddenJargon = [
      "GET /api",
      "POST /api",
      "FastAPI",
      "PostgreSQL",
      "OPS_API_KEY",
      "DELLIVERY_TMS_API_KEY",
      "CUSTOMER_NOT_REACHABLE",
      "UNKNOWN_PENDING_RECONCILIATION",
      "tms_operations",
    ];
    for (const term of forbiddenJargon) {
      assert.equal(filtersHtml.includes(term), false, term);
    }

    const rootDir = path.resolve(__dirname, "../../..");
    const filesToCheck = [
      path.join(rootDir, "features/conversations/types.ts"),
      path.join(rootDir, "features/conversations/filters.ts"),
      path.join(rootDir, "features/conversations/formatters.ts"),
      path.join(rootDir, "features/conversations/api.ts"),
      path.join(rootDir, "features/conversations/conversations-inbox-view.tsx"),
      path.join(rootDir, "features/conversations/conversation-detail-view.tsx"),
      path.join(rootDir, "features/conversations/components/conversation-filters.tsx"),
      path.join(rootDir, "features/conversations/components/conversation-list.tsx"),
      path.join(rootDir, "features/conversations/components/conversation-thread.tsx"),
      path.join(rootDir, "features/conversations/components/shipment-context-panel.tsx"),
      path.join(rootDir, "features/conversations/components/takeover-controls.tsx"),
    ];

    for (const filePath of filesToCheck) {
      const content = fs.readFileSync(filePath, "utf8");
      assert.equal(content.includes("dangerouslySetInnerHTML"), false, filePath);
      assert.equal(content.includes("OPS_API_KEY"), false, filePath);
      assert.equal(content.includes("DELLIVERY_TMS_API_KEY"), false, filePath);
      assert.equal(content.includes("localStorage"), false, filePath);
      assert.equal(content.includes("sessionStorage"), false, filePath);
    }
  });
});
