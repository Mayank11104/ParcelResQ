# ParcelResQ — Technical Debt, Risks, and Hackathon Roadmap

This document catalogs verified technical debt, unresolved security/reliability gaps, current working capabilities, and the dependency-aware roadmap from **Stage 5.1** toward a complete, deployable submission for **AccioJob India AI Open 2026**.

---

## 1. Known Issues, Technical Debt, and Risks

### CRITICAL Priority

| ID | Issue / Risk | Why It Matters | Required Resolution |
|---|---|---|---|
| **CRIT-01** | **No AI Agent Orchestrator (`Stage 5.2`) or Customer Message Pipeline** | ParcelResQ currently cannot receive customer replies, classify Hinglish/Hindi/Tamil/English intents, or drive autonomous recovery workflows end-to-end. | Design and implement Stage 5.2 stateful orchestrator linking inbound chat turns -> PII redaction -> Nova 2 Lite structured output -> `recovery/rules.py` -> `RecoveryService`. |
| **CRIT-02** | **Required Hackathon Eval Hooks (`/api/eval/*`) & 300-Case Evaluation Harness Missing** | `ps.md` automated grading requires `POST /api/eval/conversations` and `POST /api/eval/conversations/{id}/messages` (`M`/`Eval`), and `G1` requires benchmarking outcome accuracy & `₹` cost across the `300` `sample_conversations.jsonl` transcripts. Neither exists yet. | Implement `backend/app/features/evaluation/` gated by `ENABLE_EVAL_HOOKS=true` (scoping `tms_api_key` cleanly without logging/LLM leaks) alongside an automated 300-case evaluation runner. |
| **CRIT-03** | **Customer Chat (`/chat/[conversationId]`) Disconnected & Unauthenticated** | The WhatsApp-style customer UI cannot send or receive live messages, and `customer_token_hash` issuance/verification endpoints do not exist. | Implement tokenized customer session links, customer message submission endpoint, polling/SSE updates, and `sending -> sent` status reconciliation. |
| **CRIT-04** | **LLM PII Scrubbing Gateway Missing Ahead of Stage 5.2** | `client_brief.md` strictly prohibits sending raw customer phone numbers or street addresses to third-party AI logs/models. Only structural DB minimization exists so far. | Build an explicit PII placeholder redaction/rehydration step in the Stage 5.2 orchestrator before invoking `BedrockLLMClient.agenerate_text()`. |
| **CRIT-05** | **No Live Public Deployment** | Submission requires a publicly accessible application without manual operator setup (`submission_req/req.txt`). Currently only localhost works. | Deploy single-worker FastAPI + Next.js BFF + managed PostgreSQL + HTTPS origin (`PARCELRESQ_APP_ORIGIN`) + IAM role for Bedrock. |

### HIGH Priority

| ID | Issue / Risk | Why It Matters | Required Resolution |
|---|---|---|---|
| **HIGH-01** | **No Automatic Background NDR Polling Scheduler** | Dellivery TMS webhooks drop events (`kickoff_transcript.md`), and currently polling only runs manually via `POST /api/ndr/poll`. | Add an in-process background asyncio scheduler (respecting `RequestPriority.BACKGROUND` & `25 RPM` cap) polling `GET /v1/ndr` periodically. |
| **HIGH-02** | **Operator Mutations & Internal Note Creation Disabled in Inbox UI** | Backend and BFF APIs for takeover, release, resolve, operator replies, and notes are ready, yet `TakeoverControls` keeps every button disabled. | Enable interactive handlers in Phase 4 UI with loading states, idempotency keys, error alerts, and optimistic/verified thread updates. |
| **HIGH-03** | **Four Dashboard Pages (`/recovery`, `/operations`, `/analytics`, `/settings`) Are Placeholders** | Judges and ops leads expect visibility into recovery write-backs (`tms_operations`), manual reconciliation triggers, RTO rescued metrics, and `₹` cost per rescued shipment (`ps.md` G1, M5). | Wire `/recovery` and `/operations` to existing `GET /api/recovery/operations` (+ BFF), and implement `/analytics` cost & resolution time metrics. |
| **HIGH-04** | **Stage 3.5 B3 HTTP Hardening Missing (Headers, CORS, Endpoint Rate Limits)** | Public FastAPI & Next.js endpoints lack strict security headers (`CSP`, `X-Frame-Options`, `Referrer-Policy`), strict CORS policy, and rate limiting against `/api/auth/login` credential stuffing. | Implement Stage 3.5 B3 middleware across FastAPI and `next.config.ts` headers + brute-force throttling on `/api/auth/login`. |
| **HIGH-05** | **Stateless Operator JWT Lacks Immediate Logout Revocation** | Logging out clears the browser cookie, but a captured Bearer JWT remains valid up to `OPERATOR_TOKEN_TTL_SECONDS` (`3600s`). | Keep TTL short (`15–60 min`) and add a lightweight PostgreSQL `revoked_tokens (jti)` check if immediate revocation is required for production. |
| **HIGH-06** | **Global Bedrock Profile May Route Outside India** | `global.amazon.nova-2-lite-v1:0` routes dynamically across AWS regions, raising potential data-residency concerns if PII ever slipped into prompts. | Combine strict Stage 5.2 PII redaction with regional profile evaluation (`apac.*` / India inference availability) and explicit privacy disclosure. |
| **HIGH-07** | **1-Reminder Non-Response Timer & Automated `STOP` Enforcement Not Wired** | Challenge requirement M3 & M6 mandates sending exactly 1 reminder on silence and automatically triggering TMS `opt-out` on `STOP`. | Implement deterministic conversation rules/timers in Stage 5.2 (`conversations` reminder tracking + pre-LLM `STOP` keyword fast-path to `RecoveryService.execute_opt_out`). |

### MEDIUM Priority

| ID | Issue / Risk | Why It Matters | Required Resolution |
|---|---|---|---|
| **MED-01** | **Uncommitted Changes Spanning Four Sub-Stages in Working Tree** | Commit `970a226` predates Stage 4B.3A, Auth/Landing UI, 4B.3B Phases 1–3, and Stage 5.1. Large uncommitted diffs hinder clean rollback and competition commit history review. | Stage and commit cleanly by feature once documentation audit is approved. |
| **MED-02** | **Single-Process Limiter Restriction (`--workers 1`)** | Running multi-worker Uvicorn/replicas multiplies per-key throughput beyond `25 RPM` / `30 RPM`, triggering `429` storms. | Enforce `--workers 1` in launch/deployment config; migrate `PerKeyRateLimiterRegistry` to Redis if scaling horizontally. |
| **MED-03** | **`docs/API.md` Retained as Legacy Index Stub (`API_REFERENCE.md` Canonical)** | Readers checking legacy `docs/API.md` must follow the pointer rather than expecting duplicate specs. | `docs/API.md` now cleanly redirects to `API_REFERENCE.md`, while M1 `docs/discovery.md` has been populated for Stage 0–5.1 baseline; keep both updated after Stage 5.2+ features ship. |
| **MED-04** | **Single Configured Demo Operator (`DEMO_OPERATOR_USERNAME`)** | Supports 1 operator identity per deployment rather than distinct multi-operator accounts. | Acceptable for single-desk hackathon pilot; document credentials cleanly or add multi-user DB table post-pilot. |
| **MED-05** | **Webhook Single-Tenant Binding & Zero Provider Cryptographic Signature** | `WEBHOOK_TMS_API_KEY` binds webhooks to one tenant, and `authenticity_verified` remains `False`. | Keep mandatory polling active and avoid multi-tenant self-serve webhooks without per-tenant callback secrets. |

### LOW Priority

| ID | Issue / Risk | Why It Matters | Required Resolution |
|---|---|---|---|
| **LOW-01** | **Docker PostgreSQL Service Not Auto-Started on Windows Host** | Previously blocked DB-dependent `pytest` fixtures until `parcelresq-postgres` was explicitly started via Docker Compose. | Ensure `docker compose up -d` runs before local dev/test runs and configure Postgres service containers in CI. |
| **LOW-02** | **Static Test Fixtures vs Live Views Coexist in `conversations` Components** | Slight prop branching overhead between fixture tests and live views. | Keep unit-test isolation without adding production risk. |
| **LOW-03** | **Zero Automated CI Pipeline (`.github/workflows` absent)** | Regressions require manual `pytest` and `npm test` execution before commits. | Add lightweight GitHub Actions workflow running frontend `npm test` + non-DB backend tests + Postgres service container. |

---

## 2. Current Project State Snapshot

### What Is Working Right Now
- **Dellivery TMS Integration & Durable Write-Back:** Full client (`25 RPM` priority limiter, `Retry-After`, exponential backoff retries, `Idempotency-Key`, shipment timeline reconciliation), `shipments`/`ndr_cases`/`tms_operations`/`customer_opt_outs` tables with composite tenant FKs, chunked NDR bulk ingestion, deterministic IST/address/pincode/anti-promise/opt-out rules engine, and manual polling/hydration-only webhooks.
- **Operator Auth & Live Ops Console (`/`, `/login`, `/overview`, `/ndr`, `/ndr/[id]`, `/conversations`, `/conversations/[id]`):** End-to-end cookie-authenticated Next.js BFF + FastAPI backend serving live dashboard metrics, paginated/filtered Delivery Issues with masked PII, and read-only customer conversations + isolated internal notes.
- **Bedrock Foundation (`Stage 5.1`):** Isolated, lazy, input/output-bounded `BedrockLLMClient` targeting Amazon Nova 2 Lite (`global.amazon.nova-2-lite-v1:0`).

### What Does Not Work or Is Not Yet Implemented
- Autonomous AI customer replies, Hinglish/Hindi/Tamil/English NLP extraction, or multi-turn state progression (`Stage 5.2`).
- Customer chat live messaging & customer token authentication (`/chat/[conversationId]` shows offline unavailable state).
- Clicking interactive operator buttons in `/conversations/[id]` (disabled in Phase 3 UI).
- Dedicated Recovery UI (`/recovery`), Operations Monitor UI (`/operations`), Analytics/Cost Dashboard (`/analytics`), Settings (`/settings`).
- Automatic background NDR polling, `1`-reminder timer, `/api/eval/conversations*` evaluator hooks, 300-conversation evaluation harness, Stage 3.5 B3 HTTP security headers, and live cloud deployment.

### Last Completed Stage (Verified by Repo Evidence)
**Stage 5.1 — Secure Amazon Bedrock Integration** (`backend/app/integrations/llm/*`, `tests/test_bedrock_client.py`), preceded by **Stage 4B.3B Phase 3 (Live Read-Only Conversations UI)** and **Stage 4B.3A (Operator Auth & Conversation APIs)**.

---

## 3. Recommended Sequence to Hackathon Completion

> **Immediate Next Activity:** **Stage 5.2 — Agent Orchestration Design** *(architecture & planning only until reviewed and approved)*.

```mermaid
flowchart LR
    S51["Stage 5.1: Bedrock Client (DONE)"]
    S52["Stage 5.2: Agent Orchestration Design (NEXT PLAN)"]
    S53["Stage 5.3: Customer Msg Pipeline, PII Masking & Structured Output"]
    S54["Stage 5.4: Eval APIs (/api/eval/*) & 300-Convo Harness"]
    S55["Stage 5.5: Live Customer Chat + Operator Actions Enabled + 1-Reminder"]
    S56["Stage 5.6: Recovery/Ops/Analytics Pages + Auto Polling + Final M1 Sync"]
    S57["Stage 5.7: Stage 3.5 B3 Hardening + Live Deployment + AI Usage Log"]

    S51 --> S52 --> S53 --> S54 --> S55 --> S56 --> S57
```

1. **Stage 5.2 (Next Step — Planning Only):** Design the deterministic conversation agent graph: `STOP`/opt-out immediate fast-path -> `human_takeover` gate -> PII placeholder scrubber -> Nova 2 Lite strict structured extraction (`language`, `intent`, `date`, `slot`, `address_patch`, `sentiment`) -> `recovery/rules.py` validator -> `RecoveryService` idempotent execution -> honest confirmation composer.
2. **Stage 5.3 (Core Agent Implementation & PII Gateway):** Implement `agent` orchestrator, strict Pydantic LLM output parser, zero-PII prompt sanitizer, and customer message persistence loop.
3. **Stage 5.4 (Evaluation Hooks & 300-Conversation Harness):** Implement `POST /api/eval/conversations` and `POST /api/eval/conversations/{id}/messages` behind `ENABLE_EVAL_HOOKS`, scoping evaluator-supplied `tms_api_key` strictly in request/session context, and benchmark accuracy + token `₹` cost across `sample_conversations.jsonl` (`300` cases).
4. **Stage 5.5 (Live Chat & Interactive Console Actions):** Add customer token authentication (`conversations.customer_token_hash`), connect `/chat/[conversationId]` end-to-end, enable `Take Over`/`Release`/`Resolve`/`Reply`/`Notes` controls in `/conversations/[id]`, and add the 1-reminder background timer.
5. **Stage 5.6 (Remaining UI & Background Sync):** Wire `/recovery`, `/operations`, and `/analytics` (RTO rate, reattempt success, resolution time, cost per rescue) + automatic background NDR polling + populate `docs/discovery.md`.
6. **Stage 5.7 (B3 Hardening, Deployment & Submission):** Complete Stage 3.5 B3 (CORS, security headers, auth rate limit), deploy to cloud, run full end-to-end live verification, publish commit history, AI usage log, and test credentials checklist.
