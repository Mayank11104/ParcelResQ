# ParcelResQ — Master Project Documentation

- **Tagline:** Save Parcels. Reduce RTO. Restore Trust.
- **Track:** AccioJob India AI Open 2026 — Forward Deployed Engineer (Build Track, *Dellivery NDR Rescue*)
- **Current Milestone:** Stage 5.1 Complete (`Secure Amazon Bedrock Integration`); **Immediate Next Planned Step:** Stage 5.2 — Agent Orchestration Design *(planning only)*

---

## 1. Documentation Suite Index

Each technical aspect of ParcelResQ is documented in dedicated, cross-referenced files inside `ParcelResQ/docs/`:

| Document | Scope | Link |
|---|---|---|
| **Master Overview (This Document)** | Product overview, hackathon requirements fit, quick-start onboarding, cross-doc index | [PROJECT_MASTER_DOCUMENTATION.md](PROJECT_MASTER_DOCUMENTATION.md) |
| **Chronological History** | Stage 0 (Discovery) through Stage 5.1 (Bedrock) progression, git SHAs, dataset analysis | [DEVELOPMENT_HISTORY.md](DEVELOPMENT_HISTORY.md) |
| **Architecture & Stack** | System boundaries, 7 Mermaid diagrams, BFF isolation, rate limiter trade-offs, full package inventory | [ARCHITECTURE.md](ARCHITECTURE.md) |
| **API Reference** | FastAPI endpoints, Next.js BFF routes, auth schemes, Dellivery TMS `/v1/*` contract, eval gaps | [API_REFERENCE.md](API_REFERENCE.md) |
| **Database Schema** | All 7 PostgreSQL 17 tables, ER diagram, composite tenant FKs, Alembic history (`112a6e7052ab`) | [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md) |
| **Security & Reliability Audit** | Control-by-control assessment (`PASS`/`PARTIAL`/`FAIL`/`NOT VERIFIED`), PII, Bedrock guardrails | [SECURITY_AUDIT.md](SECURITY_AUDIT.md) |
| **Testing & Verification** | Current verified session checks (`npm test`, `pytest` unit subset) vs historical `REPORTED` runs | [TESTING_AND_VERIFICATION.md](TESTING_AND_VERIFICATION.md) |
| **Implementation Status** | 21-module master matrix, frontend page status, uncommitted tree inventory | [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md) |
| **Roadmap & Tech Debt** | Prioritized issues (`CRITICAL` to `LOW`), current state summary, Stage 5.2+ sequence | [ROADMAP.md](ROADMAP.md) |
| **Discovery Note (`M1`)** | Problem statement, buyer personas, dataset telemetry, functional/NFR scope, targets | [discovery.md](discovery.md) |
| **API Index Stub** *(Pointer)* | Lightweight index redirecting legacy `docs/API.md` readers to `API_REFERENCE.md` | [API.md](API.md) |
| **Design System** *(Pre-existing)* | ML.ai Infinite design tokens, Host Grotesk typography, WCAG 2.2 AA UI guidelines | [DESIGN_SYSTEM.md](DESIGN_SYSTEM.md) |

> **Scope Note:** `ParcelResQ` does **not** yet have a complete interactive operator console or connected customer chat—`/conversations` UI mutations remain disabled in read-only mode, `/chat/[conversationId]` is a disconnected UI shell, and `/recovery`, `/operations`, `/analytics`, and `/settings` are placeholders ([IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md)).

---

## 2. Product & Hackathon Context Summary

Dellivery manages fulfillment for roughly 2,000 D2C brands where **~18% of COD shipments** fail first-attempt delivery, generating Non-Delivery Reports (NDRs) that cost **INR 150–200** per Return-to-Origin (RTO). Manual calling by a 40-person NDR desk in Gurugram reaches only **~35%** of customers.

### Core Functional & Business Invariants Verified in Code
- **Three-Way Boundary Separation:** External Dellivery TMS (`/v1/*` inside `backend/app/integrations/dellivery_tms/`), internal ParcelResQ APIs (`/api/*`), and future evaluator hooks (`/api/eval/*` under `ENABLE_EVAL_HOOKS`) are strictly isolated.
- **Deterministic Authority Over LLMs:** Reattempt date windows (`today..today+3` IST excluding Sundays, slots `morning|afternoon|evening`), 3-field address completeness + live TMS pincode serviceability (`GET /v1/pincodes/{pincode}`), COD-only prepaid conversions, anti-promise guards (no refunds/discounts/free delivery), `RTO_CONFIRMED` guards, and `STOP` suppression run deterministically in Python (`backend/app/features/recovery/rules.py`) and PostgreSQL—never in unguarded LLM logic.
- **Durable TMS Write-Back Safety:** Every write persists a `PENDING` outbox row (`tms_operations`), acquires a row lock, respects the single-process **25 RPM** priority rate limiter, preserves deterministic `Idempotency-Key` values across retries, reconciles lost responses via `GET /v1/shipments/{awb}`, and never claims `SUCCEEDED` on uncertain or unsafe payment-link outcomes.
- **Strict PII & Credential Isolation:** Browser clients never receive `OPS_API_KEY`, `DELLIVERY_TMS_API_KEY`, AWS credentials, raw customer phones, street `line1`, or raw operator JWTs. Logs apply pattern redaction via `RedactingFormatter`.

---

## 3. Architecture & Module Map at a Glance

- **Backend (`backend/app/`):** Python `3.13.1`, FastAPI `0.168.4`, SQLAlchemy `2.1.10` async (`asyncpg`), Alembic (`112a6e7052ab` head), HTTPX `0.29.0`, Boto3 `1.45.8` (Amazon Bedrock Converse targeting `global.amazon.nova-2-lite-v1:0` in `ap-south-1`). Implemented features: `core`, `shared`, `auth`, `operations`, `ndr`, `recovery`, `conversations`, `integrations/dellivery_tms`, `integrations/llm`. Directory placeholder only: `features/evaluation/`. See [ARCHITECTURE.md](ARCHITECTURE.md), [API_REFERENCE.md](API_REFERENCE.md), and [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md).
- **Frontend (`frontend/`):** Next.js `16.5.3` App Router, React `19.3.1`, TypeScript, Tailwind CSS v4, `Host Grotesk`, server-side BFF with cookie sessions (`__Host-parcelresq_op_session` in prod) and fail-closed `Origin`/`Referer` enforcement. Live connected routes: `/`, `/login`, `/overview`, `/ndr`, `/ndr/[id]`, `/conversations`, `/conversations/[id]` *(read-only preview controls)*. Placeholders/disconnected: `/recovery`, `/operations`, `/analytics`, `/settings`, `/chat/[conversationId]`. See [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md).

---

## 4. Developer Onboarding & Safe Local Setup

### Prerequisites
- Docker Desktop (for `postgres:17-alpine`)
- Python `3.13` with existing `backend/venv`
- Node.js (`^20` / npm) for Next.js frontend
- AWS CLI v2 configured with a local profile (`AWS_PROFILE=parcelresq`) for optional Bedrock smoke runs *(never store static AWS keys in `.env`)*

### Step-by-Step Local Runbook
1. **Start PostgreSQL 17:**
   ```powershell
   docker compose up -d
   ```
2. **Configure Backend Environment (without committing secrets):**
   Copy `backend/.env.example` to `backend/.env` and populate placeholders (`DATABASE_URL`, `DELLIVERY_TMS_API_KEY`, `OPS_API_KEY`, `WEBHOOK_INGEST_SECRET`, `OPERATOR_AUTH_SECRET`, `DEMO_OPERATOR_USERNAME`, `DEMO_OPERATOR_PASSWORD_HASH`, `AWS_REGION`, `AWS_PROFILE`).
3. **Run Migrations & Backend Server (`--workers 1` mandatory):**
   ```powershell
   cd backend
   .\venv\Scripts\alembic.exe upgrade head
   .\venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000 --workers 1
   ```
   *(Single-worker mode is mandatory while `PerKeyRateLimiterRegistry` lives in process memory.)*
4. **Configure Frontend Server Environment & Run Dev Server:**
   Copy `frontend/.env.example` to `frontend/.env` (`PARCELRESQ_BACKEND_URL`, `OPS_API_KEY`, optional `DELLIVERY_TMS_API_KEY`), then:
   ```powershell
   cd frontend
   npm install
   npm run dev
   ```
5. **Run Offline Verification Suites:**
   - **Frontend (`VERIFIED`):** `cd frontend && npm test` (`64 passed, 0 failed` across `21` suites)
   - **Full Offline Backend Suite (`VERIFIED` with `parcelresq-postgres` running):**
     ```powershell
     cd backend
     .\venv\Scripts\pytest.exe -v
     ```
     *Observed result:* **`96 passed, 1 skipped in 22.86s`** (`test_controlled_live_sandbox_smoke` skipped unless `RUN_LIVE_TMS_TESTS=1`).
   - **Stage 5.1 Bedrock & Security Subset (`VERIFIED`):** `.\venv\Scripts\pytest.exe -v tests/test_bedrock_client.py tests/test_security_and_config.py` → **`23 passed in 3.76s`** (`15` Bedrock cases across `8` test functions + `8` Security/Config cases; see [TESTING_AND_VERIFICATION.md](TESTING_AND_VERIFICATION.md) for scope reconciliation).

---

## 5. Pre-Stage-5.2 Open Implementation Gaps & Mandatory Design Gates

Before designing or implementing the Stage 5.2 AI agent orchestrator, these **7 verified implementation gaps** remain open across backend, security, frontend, and evaluation layers ([ROADMAP.md](ROADMAP.md), [SECURITY_AUDIT.md](SECURITY_AUDIT.md)):

1. **Free-Text Customer PII Scrubbing (Not Implemented — Mandatory Before Bedrock Chat Calls):** Display/DB masking does not protect free-text customer messages in Hinglish, Hindi, Tamil, and English. A tested free-text scrubber (phones, house/street addresses, unnecessary names) must sit ahead of `BedrockLLMClient`.
2. **Global Inference Routing (`global.amazon.nova-2-lite-v1:0`):** Cross-region inference from `ap-south-1` can process requests outside India (`PARTIAL` data-residency posture).
3. **Authentication & HTTP Hardening (Open / Stage 3.5 B3):** Login rate limiting, HTTP security response headers (`CSP`, `X-Frame-Options`, `Referrer-Policy`), CORS middleware, and immediate operator JWT revocation (`immediate_revocation: false`) are not implemented yet.
4. **Customer Authentication & Chat Connectivity (Not Implemented):** `/chat/[conversationId]` is a disconnected offline UI shell; customer token issuance/verification (`customer_token_hash`) and messaging routes do not exist.
5. **Operator Console Action Controls (Disabled in UI):** `Take Over`, `Release`, `Resolve`, `Send Operator Reply`, and `Add Internal Note` remain disabled in `/conversations/[id]` (`Preview Only`).
6. **Background NDR Polling Scheduler (Not Implemented):** Syncing relies on manual `POST /api/ndr/poll` calls; automated periodic polling is required because Dellivery TMS webhooks drop events.
7. **Evaluation Framework & 300-Case Harness (Not Implemented):** Neither `/api/eval/conversations*` endpoints nor an automated evaluation harness over `sample_conversations.jsonl` (`300` cases) has been built.

---

## 6. Summary of Audit & Hackathon Submission Readiness

Checked against `submission_req/req.txt`:

| Submission Requirement | Current Alignment | Gap / Reference |
|---|---|---|
| **Public repo & commit history** | Git initialized cleanly with milestone history (`8edb207` -> `970a226`) | Stage & commit pending Stage 4B.3A/4B.3B/5.1 changes cleanly ([ROADMAP.md](ROADMAP.md) `MED-01`) |
| **`README.md`, `ARCHITECTURE.md`, `.env.example`, zero leaked secrets** | Present, accurate, and sanitized (`RedactingFormatter` + `.gitignore`); M1 `docs/discovery.md` populated | Keep [discovery.md](discovery.md) synced post-Stage 5.2 and prepare public AI usage log ([ROADMAP.md](ROADMAP.md) `MED-03`) |
| **Working live application & test logins** | Local localhost stack + demo operator auth works end-to-end | Not yet deployed publicly (`CRIT-05`); agent orchestrator (`Stage 5.2`) not built (`CRIT-01`) |
| **Exact evaluator endpoints (`/api/eval/*`)** | `ENABLE_EVAL_HOOKS` flag ready in `config.py` | Evaluator router & agent loop unimplemented (`CRIT-02`) |
| **Feature completeness (chat, AI, timeline, analytics, AI usage log)** | Backend TMS, NDR, Recovery, Auth, Conversation DB/API, and Bedrock provider done | Missing Stage 5.2+ agent pipeline, customer chat connectivity, auto-polling, B3 headers, analytics cost metric, and AI usage log ([IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md)) |
