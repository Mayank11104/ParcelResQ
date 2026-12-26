# ParcelResQ — Discovery & Problem Scoping Note (`M1`)

- **Project:** ParcelResQ — *Save Parcels. Reduce RTO. Restore Trust.*
- **Challenge:** AccioJob India AI Open 2026 (Forward Deployed Engineer — Build Track: *Dellivery NDR Rescue*)
- **Primary Sources:** `ps.md`, `client_brief.md`, `kickoff_transcript.md`, `ndr_events.jsonl` (`2,000` records), `sample_conversations.jsonl` (`300` records)

> **Epistemic Boundary:** Statistics in Sections 1–4 reflect **client-supplied challenge/dataset inputs**. ParcelResQ has not yet run a live production rollout; live RTO reduction, reattempt delivery rate, and resolution latency metrics are therefore pilot targets rather than measured runtime outcomes.

---

## 1. Problem Statement & Business Context

Dellivery manages last-mile logistics for approximately **2,000 D2C brands**. According to the client brief (`client_brief.md`):
- About **18% of Cash-on-Delivery (COD)** shipments fail on their first delivery attempt, generating a Non-Delivery Report (**NDR**).
- Every failed shipment that converts into a Return to Origin (**RTO**) costs the brand **INR 150–200** in two-way freight and causes merchant churn.
- Today, Dellivery's **40-person NDR desk in Gurugram** manually dials customers from spreadsheets, reaching roughly **35%** of failed shipments—frequently after the courier has already marked the parcel for RTO.

ParcelResQ aims to replace delayed manual calling with fast, multilingual, WhatsApp-style customer recovery backed by deterministic transport rules, reliable Delivery TMS synchronization, and human-supervised escalation.

---

## 2. User Personas & Needs

| Persona | Role | Key Pain Points & Core Needs |
|---|---|---|
| **End Customer (COD Buyer)** | Expects parcel across metro & Tier 2/3 India | Wants quick, clear chat in **English, Hindi, Hinglish, or Tamil** to pick a valid slot, fix an address/landmark, pay online, cancel an unwanted order, or opt out (`STOP`). |
| **NDR Desk Operator / Lead** *(e.g., Fatima)* | Frontline recovery coordinator in Gurugram | Overwhelmed by spreadsheet dialing (`~35%` reach); needs unified conversation history, immediate escalation for angry/abusive buyers or rider-dispute flags, internal notes, and clean manual takeover. |
| **Head of Last-Mile Ops / Brand Ops** *(e.g., Ritu Malhotra)* | Owns RTO reduction, courier discipline, and unit cost | Needs <30-minute buyer contact, zero double-booked courier reattempts (which incur courier penalties), zero unauthorized discount/refund promises, PII compliance, and cost-per-rescued-order telemetry. |

---

## 3. Dataset Findings (`ndr_events.jsonl` & `sample_conversations.jsonl`)

### 3.1 `ndr_events.jsonl` (`2,000` Seeded Pilot Events)
Direct inspection of all `2,000` events reveals:
- **Payment Mode & Attempt Distribution:** `2,000 / 2,000` (`100%`) are **COD** shipments; `985` are `attempt_no = 1` and `1,015` are `attempt_no = 2`.
- **NDR Failure Categories (`reason_code`):**
  - `CUSTOMER_NOT_REACHABLE`: **757** (`37.85%`)
  - `ADDRESS_ISSUE`: **462** (`23.10%`)
  - `FUTURE_DELIVERY_REQUESTED`: **270** (`13.50%`)
  - `CUSTOMER_REFUSED`: **266** (`13.30%`)
  - `COD_NOT_READY`: **245** (`12.25%`)
- **Language Metadata Gap:** `customer.preferred_language` is `null` across all `2,000` events—meaning the system cannot rely on TMS pre-tagging alone and must detect/adapt dynamically from customer replies or sensible defaults.

### 3.2 `sample_conversations.jsonl` (`300` Annotated Dialogues)
- **Language Breakdown:** `en`: **94** (`31.3%`), `hinglish`: **88** (`29.3%`), `hi`: **69** (`23.0%`), `ta`: **49** (`16.7%`).
- **Expected Gold Outcome Actions:** `reattempt` (`97`), `address_update` (`55`), `prepaid` (`31`), `rto` (`26`), `no_reply` (`21`), `close_politely` (`20`), `redirect` (`18`), `no_promise` (`17`), `opt_out` (`15`).
- **Behavioral Edge Cases:** Includes abusive/frustrated replies, out-of-window date requests, incomplete addresses missing house number/landmark/pincode, invalid unserviceable pincodes (`must_reject_pincode`), attempts to extract discounts/refunds (`no_promise`), off-topic turns (`redirect`), and `STOP` requests (`opt_out`).

---

## 4. Key Customer Recovery Scenarios

1. **Schedule Reattempt (`CUSTOMER_NOT_REACHABLE` / `FUTURE_DELIVERY_REQUESTED`):** Validate date in **today to today + 3 days (IST)** excluding **Sundays**, restrict slot to `morning | afternoon | evening`, confirm cleanly, and call `/reattempt`.
2. **Correct Delivery Address (`ADDRESS_ISSUE`):** Collect house/flat number, nearby landmark, and 6-digit pincode; verify `GET /v1/pincodes/{pincode}` (`valid && serviceable`) prior to `POST /address` (verified live TMS behavior leaves status `NDR` without auto-scheduling reattempt).
3. **Switch COD to Prepaid (`COD_NOT_READY`):** Trigger `POST /payment-mode` (`prepaid`) and surface valid HTTPS `payment_link`—**strictly without promising discounts, waivers, or cashback**.
4. **Refusal / Unrecognized Order (`CUSTOMER_REFUSED`):** Handle buyer refusal or `"never ordered this"` disputes politely and trigger `POST /rto` when confirmed.
5. **Opt-Out Enforcement (`STOP`):** Immediately trigger `POST /opt-out`, mark permanent tenant-level suppression, and cease messaging.
6. **Non-Response Limit (`no_reply`):** Send **at most one reminder**, then hand off cleanly to operations without spamming.
7. **Abuse, Legal Threats & Unresolved Escalations:** Close politely or freeze automation via human takeover with operator-only internal notes.

---

## 5. Requirements, Constraints & Scope Boundaries

### Functional Requirements (`M1`–`M6`, `G1`–`G2`, Eval Hooks)
- **Ingestion & Recovery (`M2`, `M4`):** Resilient TMS client (`GET /v1/ndr`, `GET /v1/shipments/{awb}`, `GET /v1/pincodes/{pincode}`, 5 mutation POSTs), webhook + mandatory paginated polling fallback, durable idempotent write-back, and per-shipment event visibility.
- **Conversation & Safety (`M3`, `M6`):** Multilingual chat (`en`, `hinglish`, `hi`, `ta`), structured outcome capture + confirmation, 1-reminder cap, polite refusal/abuse handling, PII exclusion from LLM prompts/logs, anti-promise enforcement, `STOP` suppression.
- **Ops Console & Evaluation (`M5`, `G1`, `G2`, Eval):** Live filtered issue list, conversation view with human takeover, metrics, 300-conversation eval harness + cost tracking, and **exact evaluator endpoints (`POST /api/eval/conversations`, `POST /api/eval/conversations/{id}/messages`)** gated by environment flag.

### Non-Functional Requirements & Technical Constraints
- **TMS Resilience:** **30 requests/minute per API key** ceiling (ParcelResQ caps itself at **25 RPM**), random HTTP `5xx` errors, dropped write responses requiring `Idempotency-Key` + `GET /v1/shipments/{awb}` reconciliation, and unreliable webhooks requiring periodic polling.
- **Privacy & Security:** Customer phones and street addresses excluded from external AI logs and minimized at rest; credential separation across Ops, Webhooks, Operator JWTs, and TMS keys; multi-tenant isolation by `tms_key_hash`.

### Pilot Scope vs Non-Scope
- **In Scope:** Single-process FastAPI monolith + PostgreSQL 17, verified Dellivery TMS integration, Next.js Ops Console + WhatsApp-style web chat, Amazon Bedrock Nova 2 Lite integration behind deterministic rules/PII scrubbing, and hackathon evaluator endpoints.
- **Out of Scope (Current Build Phase):** Native WhatsApp Business API / Meta BSP onboarding, outbound voice telephony (bonus item), multi-worker distributed Redis throttling, payment gateway ownership (reuses TMS `payment_link`), and unauthorized refund/discount automation.

---

## 6. Success Metrics & Measurement Limitations

| Metric | Client Brief Pilot Target | Measurement Status & Limitations |
|---|---|---|
| **Pilot Brand RTO Rate** | Reduce from `31%` baseline to `< 24%` | **Target Only (Not Yet Measured):** Requires end-to-end agent orchestration + live pilot cohorts |
| **Reattempt Delivery Success** | `> 70%` | **Target Only (Not Yet Measured):** Requires tracking delivered closures post-TMS write-back |
| **Time to First Customer Touch** | `< 30 minutes` of failed attempt | **Target Only:** Requires automated background polling + outbound conversation trigger |
| **Median Resolution Time** | `< 2 hours` | **Target Only:** Pending customer message processing (`Stage 5.2+`) |
| **AI Cost per Rescued Shipment** | Keep lean (`< INR 10` aspiration in kickoff notes) | **Target Only:** Bedrock token counts exist in `BedrockLLMClient`; rescue attribution awaits `Stage 5.2+` & `/analytics` |
