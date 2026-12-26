import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { describe, it } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { LandingPage } from "@/features/landing/landing-page";

describe("ParcelResQ Public Landing Page", () => {
  it("renders all required sections, tagline, navigation links, and honest product positioning", () => {
    const html = renderToStaticMarkup(<LandingPage />);

    // Brand identity & hero copy
    assert.match(html, /ParcelResQ/);
    assert.match(html, /Save Parcels\. Reduce RTO\. Restore Trust\./);
    assert.match(html, /Every failed delivery deserves a second chance\./);
    assert.match(html, /Explore the platform/);
    assert.match(html, /Operator sign in/);

    // Navigation & CTA routes
    assert.match(html, /href="#product"/);
    assert.match(html, /href="#how-it-works"/);
    assert.match(html, /href="#features"/);
    assert.match(html, /href="#trust"/);
    assert.match(html, /href="\/login"/);
    assert.match(html, /Get started/);

    // Required sections & workflow
    assert.match(html, /Failed deliveries cost more than the shipment\./);
    assert.match(html, /One workspace for delivery recovery\./);
    assert.match(html, /Detect/);
    assert.match(html, /Understand/);
    assert.match(html, /Recover/);
    assert.match(html, /Track/);
    assert.match(html, /Delivery Issues Management/);
    assert.match(html, /Conversation Workspace/);
    assert.match(html, /Recovery Management/);
    assert.match(html, /Human Takeover/);
    assert.match(html, /Delivery Operations Monitoring/);
    assert.match(html, /Recovery Analytics/);
    assert.match(html, /Automation with operational control\./);
    assert.match(html, /Make every delivery attempt count\./);
    assert.match(html, /Enter your workspace/);
    assert.match(html, /© 2026 ParcelResQ\. All rights reserved\./);

    // Explicit illustrative product preview labeling
    assert.match(html, /Illustrative Product Preview/);
    assert.match(html, /Sample Data/);
  });

  it("never contains fabricated statistics, testimonials, fake links, or unbuilt live AI claims", () => {
    const html = renderToStaticMarkup(<LandingPage />);
    const lower = html.toLowerCase();

    const forbiddenClaims = [
      "testimonial",
      "rated 5",
      "99%",
      "95%",
      "rto reduced by",
      "customers trust us",
      "soc 2",
      "iso 27001",
      "privacy@parcelresq",
      "support@parcelresq",
      "linkedin.com",
      "twitter.com",
      "coming soon",
      "whatsapp automation is live",
    ];
    for (const bad of forbiddenClaims) {
      assert.equal(lower.includes(bad), false, `Unexpected marketing claim: ${bad}`);
    }

    // Source scan for secret leakage
    const rootDir = path.resolve(__dirname, "../../..");
    const landingDir = path.join(rootDir, "features/landing");
    for (const entry of fs.readdirSync(landingDir)) {
      const text = fs.readFileSync(path.join(landingDir, entry), "utf8");
      assert.equal(text.includes("OPS_API_KEY"), false);
      assert.equal(text.includes("OPERATOR_AUTH_SECRET"), false);
      assert.equal(text.includes("DELLIVERY_TMS_API_KEY"), false);
    }
  });
});
