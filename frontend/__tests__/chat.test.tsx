import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { describe, it } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { CustomerChatView } from "@/features/chat/customer-chat-view";
import {
  CUSTOMER_CHAT_LOCALES,
  SUPPORTED_CHAT_LANGUAGES,
  getCustomerChatLocale,
  isSupportedChatLanguage,
} from "@/features/chat/locales";
import type {
  ChatLanguageCode,
  CustomerChatData,
  CustomerJourneyId,
} from "@/features/chat/types";

const EXPECTED_JOURNEY_IDS: readonly CustomerJourneyId[] = [
  "confirm_delivery",
  "reschedule_date",
  "correct_address",
  "cod_not_ready",
  "opt_out",
  "never_ordered",
  "human_assistance",
];

function listFilesRecursive(dirPath: string): string[] {
  const entries = fs.readdirSync(dirPath, { withFileTypes: true });
  const results: string[] = [];
  for (const entry of entries) {
    const fullPath = path.join(dirPath, entry.name);
    if (entry.isDirectory()) {
      results.push(...listFilesRecursive(fullPath));
    } else if (entry.isFile()) {
      results.push(fullPath);
    }
  }
  return results;
}

describe("Customer chat localization and seven customer journeys", () => {
  it("supports English, Hindi, Hinglish, and Tamil cleanly", () => {
    assert.deepEqual(SUPPORTED_CHAT_LANGUAGES, ["en", "hi", "hinglish", "ta"]);
    for (const code of SUPPORTED_CHAT_LANGUAGES) {
      assert.equal(isSupportedChatLanguage(code), true);
      const locale = getCustomerChatLocale(code);
      assert.equal(locale.code, code);
      assert.ok(locale.nativeLabel.length > 0);
      assert.ok(locale.unavailableTitle.length > 0);
      assert.ok(locale.privacyNotice.includes("STOP"));
    }
    assert.equal(isSupportedChatLanguage("fr"), false);
  });

  it("defines all 7 required customer journeys per language without unsafe compensation promises", () => {
    const forbiddenPromises = [
      "refund",
      "discount",
      "cashback",
      "free delivery",
      "guaranteed delivery",
    ];

    for (const lang of SUPPORTED_CHAT_LANGUAGES) {
      const locale = CUSTOMER_CHAT_LOCALES[lang];
      assert.deepEqual(
        locale.journeys.map((journey) => journey.id),
        EXPECTED_JOURNEY_IDS,
      );

      for (const journey of locale.journeys) {
        assert.ok(journey.quickReplyLabel.length > 0);
        assert.ok(journey.title.length > 0);
        assert.ok(journey.guidanceText.length > 0);
        const combined =
          `${journey.quickReplyLabel} ${journey.title} ${journey.guidanceText} ${journey.sampleReplyText}`.toLowerCase();
        for (const forbidden of forbiddenPromises) {
          assert.equal(
            combined.includes(forbidden),
            false,
            `Forbidden promise "${forbidden}" found in ${lang}:${journey.id}`,
          );
        }
      }

      const optOut = locale.journeys.find((j) => j.id === "opt_out");
      assert.ok(optOut?.quickReplyLabel.includes("STOP"));
    }
  });
});

describe("Customer chat standalone route safety, disabled states, and XSS protection", () => {
  it("renders a safe unavailable default with no fabricated shipment data or ops chrome", () => {
    const html = renderToStaticMarkup(
      <CustomerChatView conversationId="public-preview-session" />,
    );

    assert.match(html, /ParcelResQ/);
    assert.match(html, /Customer chat is not connected yet/);
    assert.match(html, /No live parcel linked right now/);
    assert.doesNotMatch(html, /Overview/);
    assert.doesNotMatch(html, /Operations Monitor/);
    assert.doesNotMatch(html, /Internal Team Notes/);
    assert.doesNotMatch(html, /DLV\d+/);
    assert.doesNotMatch(html, /\+91/);

    // Composer and all 7 quick-reply buttons remain strictly disabled
    assert.match(html, /<textarea[^>]*id="customer-chat-input"[^>]*disabled=""/);
    assert.match(html, /<button[^>]*disabled=""[^>]*aria-label="Send"/);
    for (const journeyId of EXPECTED_JOURNEY_IDS) {
      const pattern = new RegExp(
        `<button[^>]*disabled=""[^>]*data-journey-id="${journeyId}"`,
      );
      assert.match(html, pattern);
    }
  });

  it("renders Hindi, Hinglish, and Tamil customer chat screens cleanly", () => {
    const expectations: Record<ChatLanguageCode, RegExp> = {
      en: /Customer chat is not connected yet/,
      hi: /ग्राहक चैट अभी कनेक्ट नहीं है/,
      hinglish: /Customer chat abhi connected nahi hai/,
      ta: /வாடிக்கையாளர் உரையாடல் இன்னும் இணைக்கப்படவில்லை/,
    };

    for (const lang of SUPPORTED_CHAT_LANGUAGES) {
      const html = renderToStaticMarkup(
        <CustomerChatView
          conversationId="lang-check"
          initialData={{
            status: "unavailable",
            language: lang,
            shipment: null,
            messages: [],
          }}
        />,
      );
      assert.match(html, expectations[lang]);
    }
  });

  it("renders isolated fixture messages cleanly with XSS escaping and no fake read receipts", () => {
    const fixtureChat: CustomerChatData = {
      status: "ready",
      language: "en",
      shipment: {
        referenceCode: "Ref #DLV-908",
        cityAndPincode: "Bengaluru · 560038",
        paymentSummary: "Cash on Delivery (COD)",
        deliverySummary: "Delivery update requested",
      },
      messages: [
        {
          id: "cm1",
          senderRole: "system",
          senderLabel: "Delivery Update",
          body: "Delivery attempt #1 was unsuccessful.",
          timestamp: "2026-12-25T05:10:00Z",
          state: "received",
        },
        {
          id: "cm2",
          senderRole: "assistant",
          senderLabel: "ParcelResQ Assistant",
          body: "Hello! How would you like to proceed with this delivery?",
          timestamp: "2026-12-25T05:11:00Z",
          state: "sent",
        },
        {
          id: "cm3",
          senderRole: "customer",
          senderLabel: "You",
          body: 'Deliver tomorrow please <script>alert("xss")</script>',
          timestamp: "2026-12-25T05:12:00Z",
          state: "failed",
        },
      ],
    };

    const html = renderToStaticMarkup(
      <CustomerChatView conversationId="fixture-chat" initialData={fixtureChat} />,
    );

    assert.match(html, /Ref #DLV-908/);
    assert.match(html, /data-chat-role="system"/);
    assert.match(html, /data-chat-role="assistant"/);
    assert.match(html, /data-chat-role="customer"/);
    assert.match(html, /aria-live="polite"/);
    assert.match(html, /Not sent/);
    assert.doesNotMatch(html, /• Read</);
    assert.equal(html.includes('<script>alert("xss")</script>'), false);
    assert.match(html, /&lt;script&gt;alert\(&quot;xss&quot;\)&lt;\/script&gt;/);
  });

  it("isolates public chat source code from Ops credentials, Ops APIs, and internal notes", () => {
    const rootDir = path.resolve(__dirname, "../../..");
    const filesToAudit = [
      ...listFilesRecursive(path.join(rootDir, "features/chat")),
      ...listFilesRecursive(path.join(rootDir, "app/chat")),
    ];

    const forbiddenRefs = [
      "OPS_API_KEY",
      "DELLIVERY_TMS_API_KEY",
      "/api/ndr",
      "/api/dashboard",
      "/api/ops",
      "backend-proxy",
      "DashboardShell",
      "Sidebar",
      "ConversationInternalNote",
      "dangerouslySetInnerHTML",
    ];

    assert.ok(filesToAudit.length >= 6);
    for (const filePath of filesToAudit) {
      const content = fs.readFileSync(filePath, "utf8");
      for (const ref of forbiddenRefs) {
        assert.equal(
          content.includes(ref),
          false,
          `Forbidden reference "${ref}" found in customer chat file ${filePath}`,
        );
      }
    }
  });
});
