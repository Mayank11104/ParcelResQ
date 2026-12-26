# ParcelResQ — Development History

This document records the verified chronological progression of **ParcelResQ** from initial problem discovery through **Stage 5.1 (Secure Amazon Bedrock Integration)**, grounded strictly in Git commit history (`8edb207` through `970a226`), uncommitted workspace additions since `970a226`, source code, and pilot datasets.

For a high-level summary and cross-document navigation, see [PROJECT_MASTER_DOCUMENTATION.md](PROJECT_MASTER_DOCUMENTATION.md). For the current status of every module, see [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md).

---

## Timeline Overview

| Stage | Scope | Primary Evidence in Repository / Git | Current State |
|---|---|---|---|
| **Stage 0** | Problem Understanding, Pilot Brief & Dataset Analysis | Parent workspace `ps.md`, `client_brief.md`, `kickoff_transcript.md`, `ndr_events.jsonl`, `sample_conversations.jsonl` | Completed ([discovery.md](discovery.md) populated) |
| **Stage 1** | Architecture & Codebase Organization | `ParcelResQ/` modular layout (`backend/app/features/*`, `integrations/*`, `frontend/features/*`) | Completed |
| **Stage 2** | Backend Foundation, PostgreSQL 17 & Env Setup | Commits `9710237`, `26e37bf`, `2552d15`, `066ef42` | Completed |
| **Stage 3A** | Dellivery TMS Sandbox Integration | Commits `cbec3df`, `17164bc`, `4ddb50a` | Completed & Sandbox-Verified |
| **Stage 3B** | NDR Management & Operations Summary API | Commits `cb7e13e`, `9d4aa91`, `19b581f`, `39cdcb2`, `e26f746` | Completed |
| **Stage 3C** | Durable Recovery Ledger & TMS Write-Back | Commits `287d521`, `4530d65`, `05bf7a9` | Completed & Sandbox-Verified (`REPORTED`) |
| **Stage 3.5 / 3.6** | Security Hardening (B1, B2) & Controlled Write-Back Verification | Commits `4d4eaa8`, `959cf73`, `0d177ed`, `b667eb6`, `cfc34f8`, `d57b72a` | Completed (`B3` network hardening still pending) |
| **Stage 4 (Frontend UI)** | Design System, Shell, Overview & Delivery Issues UI | Commits `63d373f` through `ba193b7` | Implemented (4 dashboard sections remain placeholders) |
| **Stage 4B (Backend & Integration)** | Conversation DB, Service, Operator Auth, APIs, Public Landing & Live Inbox | Commits `eceb156`–`970a226` + uncommitted working tree files | Backend Auth/Conversations & Read-Only UI Implemented; Mutations Disabled |
| **Stage 5.1** | Secure Amazon Bedrock Integration (Nova 2 Lite) | Uncommitted working tree files (`backend/app/integrations/llm/*`) | Infrastructure Implemented; Zero Agent Orchestration Yet |

---

## Stage 0 — Problem Understanding and Discovery

**Challenge Context:** Built for **AccioJob India AI Open 2026** (Forward Deployed Engineer — Build Track, *Dellivery NDR Rescue*).

### Business Problem & Constraints (`client_brief.md`, `kickoff_transcript.md`, `ps.md`)
- **Scale & Baseline Loss:** Dellivery ships for roughly 2,000 D2C brands. Approximately **18% of Cash-on-Delivery (COD)** shipments fail on the first attempt (generating a Non-Delivery Report / NDR). Return-to-Origin (RTO) costs brands **INR 150–200** per parcel.
- **Manual Bottleneck:** A 40-person NDR desk in Gurugram calls customers manually from spreadsheets, reaching roughly **35%** of customers—frequently after couriers mark parcels for RTO.
- **Pilot Targets:** Reach NDR customers within **30 minutes** on WhatsApp-style chat in their language, reduce pilot brand RTO from **31% to < 24%**, achieve **> 70%** reattempt success, and keep median resolution time under **2 hours**.
- **Domain Rules & Hard Guardrails:**
  - Reattempt dates must fall within **today through today + 3 days in IST (`Asia/Kolkata`)**, excluding **Sundays**, with slots `morning`, `afternoon`, or `evening`.
  - Updated addresses require house/flat number, landmark, and a verified serviceable 6-digit pincode (via `GET /v1/pincodes/{pincode}`).
  - Replies must never promise refunds, discounts, cashback, or free delivery.
  - Sending `STOP` permanently opts the customer out via TMS (`POST /v1/shipments/{awb}/opt-out`) and local suppression.
  - Customer phone numbers and street addresses must never leak into third-party AI logs or insecure storage.

### Pilot Dataset Verification (`ndr_events.jsonl` & `sample_conversations.jsonl`)
Direct inspection of the pilot datasets confirms:
- **`ndr_events.jsonl` (`2,000` records):**
  - Top-level keys: `ndr_id`, `awb`, `brand`, `reason_code`, `courier_remark`, `attempt_no`, `attempted_at`, `payment_mode`, `cod_amount`, `customer`, `address`, `items`.
  - Reason distribution: `CUSTOMER_NOT_REACHABLE` (`757`), `ADDRESS_ISSUE` (`462`), `FUTURE_DELIVERY_REQUESTED` (`270`), `CUSTOMER_REFUSED` (`266`), `COD_NOT_READY` (`245`).
  - Payment mode: `COD` (`2,000` / 100%).
  - Attempt counts: `attempt_no == 1` (`985`), `attempt_no == 2` (`1,015`).
  - `customer.preferred_language` is `null` across all 2,000 events, requiring language detection or default fallback during initial customer outreach.
- **`sample_conversations.jsonl` (`300` records):**
  - Languages: `en` (`94`), `hinglish` (`88`), `hi` (`69`), `ta` (`49`).
  - Reason codes: `CUSTOMER_NOT_REACHABLE` (`101`), `ADDRESS_ISSUE` (`70`), `FUTURE_DELIVERY_REQUESTED` (`47`), `CUSTOMER_REFUSED` (`45`), `COD_NOT_READY` (`37`).
  - Gold action labels: `reattempt` (`97`), `address_update` (`55`), `prepaid` (`31`), `rto` (`26`), `no_reply` (`21`), `close_politely` (`20`), `redirect` (`18`), `no_promise` (`17`), `opt_out` (`15`).

### Required Evaluation Hooks (`ps.md`)
The hackathon evaluator requires two exact unbuilt endpoints gated behind an environment flag (`ENABLE_EVAL_HOOKS`, defined in `backend/app/core/config.py`):
- `POST /api/eval/conversations` with `{"awb", "tms_api_key"}`
- `POST /api/eval/conversations/{id}/messages` with `{"text"}`

> **Gap:** While `ENABLE_EVAL_HOOKS` exists in `Settings` and `backend/app/features/evaluation/` exists as a directory, **no evaluation routes or orchestrator are implemented yet**.

---

## Stage 1 — Architecture and Technology Decisions

- **Codebase Organization:** Organized strictly feature-by-feature across separate `backend/app/features/*` and `frontend/features/*` modules. External systems are isolated in `backend/app/integrations/{dellivery_tms,llm}/`.
- **Three-Way API Boundary:** External Dellivery TMS endpoints (`/v1/*`), internal ParcelResQ application APIs (`/api/*`), and future evaluation hooks (`/api/eval/*`) remain strictly separated.
- **Database Choice:** PostgreSQL 17 (`postgres:17-alpine` in `docker-compose.yml`) with async SQLAlchemy 2.0 (`asyncpg`) and Alembic migrations. No Redis/Celery was added in order to keep hackathon infrastructure lightweight.
- **Trade-Off Documented:** Because `PerKeyRateLimiterRegistry` stores sliding-window state in process memory, deployment **must run as a single FastAPI worker (`--workers 1`)** until replaced with a distributed store.
- **Initial Bootstrap Commit:** `8edb207` initialized the Next.js + Tailwind CSS v4 frontend shell with a Coming Soon landing page and `.gitignore` rules.

---

## Stage 2 — Backend Foundation

Implemented in commits `9710237`, `26e37bf`, `2552d15`, and `066ef42`:
- **`docker-compose.yml`:** Provisions `postgres:17-alpine` (`parcelresq-postgres`) on port `5432` with persistent named volume `postgres_data` and `pg_isready` health check.
- **`backend/app/core/config.py`:** Fail-clear `Settings` (`pydantic-settings`) reading `backend/.env`; requires explicit `DATABASE_URL` via `require_database_url()` with zero default password fallback.
- **`backend/app/core/database.py`:** Shared declarative `Base`, lazy `create_engine_and_sessionmaker()`, `get_db_session()`, and shutdown cleanup `dispose_engine()`.
- **`backend/app/core/logging.py` & `backend/app/shared/security.py`:** `RedactingFormatter` strips `Bearer` tokens, credential headers (`X-Ops-API-Key`, `X-Webhook-Token`, `X-TMS-API-Key`, AWS tokens/keys), TMS API keys (`tms_*`), and URL query strings (`?[REDACTED_QUERY]`). PII helpers mask customer display names, mask phone numbers, hash normalized 10-digit phones (`SHA-256`), and hash API keys (`SHA-256`).
- **Alembic & Test Suite:** Configured async Alembic (`backend/alembic/env.py`) importing all ORM models, plus offline test harness (`backend/tests/fakes/fake_tms.py`) and isolated test DB (`parcelresq_test`).

---

## Stage 3 — Dellivery TMS Integration, NDR, Operations & Recovery Management

### 3A. Dellivery TMS Integration (`backend/app/integrations/dellivery_tms/`)
Commits `cbec3df`, `17164bc`, `4ddb50a`:
- Implemented typed HTTPX client `DelliveryTMSClient` against verified live sandbox contracts (`https://d2fx6o52qv8n2b.cloudfront.net`).
- Single-process `PerKeyRateLimiterRegistry` sets a **25 RPM safety cap** (below the 30 RPM TMS ceiling) with `RequestPriority.LIVE` preempting `RequestPriority.BACKGROUND`.
- Exponential backoff with jitter retries transient `5xx` and `httpx.TransportError` failures while honoring `429 Retry-After` and rejecting `400/401/403/404/409/422` immediately as `confirmed_failure`.
- Deterministic `Idempotency-Key` (`prq-{operation_type}-{sha256[:24]}`) reused identically across retries; `reconcile_shipment_operation()` inspects `GET /v1/shipments/{awb}` (`status`, `next_attempt`, `address`, `payment_mode`, `payment_link`, `opted_out`, `timeline`) to map uncertain outcomes into `OperationOutcomeState.UNKNOWN_PENDING_RECONCILIATION` rather than falsely claiming success.
- Preserved empirical sandbox discovery: `POST /v1/shipments/{awb}/address` updates the address while leaving `status="NDR"` and `next_attempt=null`, so `update_address()` intentionally does not chain a hidden reattempt call.

### 3B. NDR Management & Operations Dashboard (`features/ndr/`, `features/operations/`)
Commits `cb7e13e`, `9d4aa91`, `19b581f`, `39cdcb2`, `e26f746`:
- Added `shipments` and `ndr_cases` ORM models (`alembic` revision `70f35ecb1a32`).
- Built shared `NdrIngestionService` for paginated polling (`GET /v1/ndr`, `next_page -> null`) and webhook intake.
- Persists only PII-minimized fields (`customer_display_name`, `customer_phone_hash`, `customer_phone_masked`, `address_city`, `address_pincode`, `address_landmark`; never raw street `line1` or raw phones).
- Implemented `GET /api/ndr`, `GET /api/ndr/{case_id}`, `POST /api/ndr/poll`, `POST /api/webhooks/tms`, and later `GET /api/dashboard/summary` (`OperationsDashboardService`).
- Added chunked PostgreSQL `pg_insert` upserts (`DEFAULT_UPSERT_CHUNK_SIZE = 500`, clamped below `30,000` parameters via `_compute_safe_chunk_size`) after bulk-polling 2,000+ records overflowed `asyncpg`'s 32,767 parameter limit.

### 3C. Recovery Management (`features/recovery/`)
Commits `287d521`, `4530d65`, `05bf7a9`:
- Created durable outbox tables `tms_operations` and `customer_opt_outs` (`978893e6d221`).
- Enforced 7-state `OperationStatus` finite state machine (`PENDING`, `IN_PROGRESS`, `SUCCEEDED`, `FAILED`, `UNKNOWN_PENDING_RECONCILIATION`, `RECONCILING`, `CANCELLED`).
- Persists `PENDING` row before TMS call (`create_or_get_operation`), checks SHA-256 `request_fingerprint` conflicts (`HTTP 409`), claims atomically via `PENDING -> IN_PROGRESS`, and executes deterministic validation (`rules.py`: IST `today..+3` no Sundays, `morning/afternoon/evening`, 3-field address completeness + live TMS pincode check, COD-only prepaid switch, anti-promise regexes, opt-out blocking, and `ALREADY_RTO` guards).
- Exposed 8 `/api/recovery/*` endpoints (reattempt, address, prepaid, rto, opt-out, list operations, detail, reconcile).

### Stage 3.5 (B1 & B2) & Stage 3.6 — Security Hardening & Live Write-Back Verification
Commits `4d4eaa8`, `959cf73`, `0d177ed`, `b667eb6`, `cfc34f8`, `d57b72a`:
- **Phase B1 (`4d4eaa8`):** Enforced fail-closed `HTTP 503` when `OPS_API_KEY` or `WEBHOOK_INGEST_SECRET` is missing; constant-time credential validation (`X-Ops-API-Key` vs `X-Webhook-Token`); strict rejection (`HTTP 403`) of caller tenant headers on webhooks; removal of unhydrated webhook JSON fallback (strictly requires `GET /v1/ndr?awb=...` + `GET /v1/shipments/{awb}`, `authenticity_verified=False`); query-param credential rejection; locked `>= 120s` stale `IN_PROGRESS` threshold inside repository/service. *(Note: `POST /api/webhooks/tms` binds to one configured tenant key via `WEBHOOK_TMS_API_KEY` or `DELLIVERY_TMS_API_KEY`.)*
- **Phase B2 (`959cf73`, `0d177ed`, `b667eb6`, `cfc34f8`, `d57b72a`):**
  - `SEC-012`: Migration `6ec6fb055bb9` ran preflight consistency checks and replaced single-column FKs with composite `(tms_key_hash, ...)` foreign keys across `shipments`, `ndr_cases`, `tms_operations`, and `customer_opt_outs` (preserving `ON DELETE SET NULL (ndr_case_id)`).
  - `SEC-018`: Strict `extra="forbid"` (`StrictRequestModel`) on recovery inputs and sanitized `RequestValidationError` HTTP `422` handler in `main.py`.
  - `SEC-020`: `validate_payment_link()` enforces `https://` URLs `<= 255` characters with zero credentials; unsafe TMS payment links route to `UNKNOWN_PENDING_RECONCILIATION` (`INVALID_PAYMENT_LINK`) with replay suppression instead of blind retries or false `SUCCEEDED`.
- **Stage 3.6 Fix (`b667eb6`, `d57b72a`):** Added `_resolve_target_ndr_case_id()` so confirmed reattempt/prepaid/rto/opt-out operations synchronize the corresponding non-terminal `ndr_cases.ndr_status` even when `ndr_case_id` was omitted in the request. Controlled live sandbox tests on an isolated tenant were reported as executed across all 5 write operations.

> **Pending from Stage 3.5:** **Phase B3** (network hardening, CORS policy, HTTP security response headers, API rate limiting on ParcelResQ routes) and **automatic background polling** (polling is currently manual `POST /api/ndr/poll`).

---

## Stage 4 — Frontend, Operator Auth & Conversation Management

### Frontend Foundation, Overview & Delivery Issues UI
Commits `77ff950` through `08c259f`:
- Configured `Host Grotesk` (`400/500/600/700`) via `next/font/google`, ML.ai Infinite semantic tokens (`#F8F7F1`, `#FFFFFF`, `#7FF8D2` Mint, `#254B47` Deep Forest), and `docs/DESIGN_SYSTEM.md`.
- Built shared responsive dashboard shell (`frontend/components/layout/{sidebar,header,dashboard-shell,navigation}.tsx`) supporting desktop auto/expanded/collapsed modes and mobile drawer.
- Built real backend-connected pages using Next.js server-side BFF (`frontend/lib/backend-proxy.ts`):
  - **`/overview` (`features/dashboard/*`):** Four-state handling (`loading`, `ready`, `empty`, `unavailable`), live `GET /api/health` and `GET /api/dashboard/summary` metrics and charts; never renders misleading zeros on errors.
  - **`/ndr` & `/ndr/[id]` (`features/ndr/*`):** Exact-match AWB search, status/reason/language filters, server-side pagination, business-friendly terminology ("Delivery Issues"), masked PII on detail view, non-clickable read-only payment link status.
- Created UI placeholder views (`PagePlaceholder`) at **`/recovery`**, **`/operations`**, **`/analytics`**, and **`/settings`**.

### Stage 4A & Stage 4B (Conversation Persistence, Operator Auth, APIs & Live Inbox)
Commits `228055b`–`ba193b7` (Stage 4A UI), `eceb156`–`970a226` (Stage 4B.1 DB & Stage 4B.2 Service), plus uncommitted workspace implementations (Stage 4B.3A, Auth UI, 4B.3B Phases 1–3):
- **Stage 4A Frontend Shells:** Built `/conversations`, `/conversations/[id]`, and standalone mobile-first `/chat/[conversationId]` UI across `en`, `hi`, `hinglish`, `ta` with 7 interactive journey layouts. All customer chat controls remain disabled/offline (`unavailableTitle: "Customer chat is not connected yet"`).
- **Stage 4B.1 Database (`112a6e7052ab`):** Added `conversations`, `conversation_messages`, and `conversation_notes` with composite tenant FKs, check constraints (`status`, `preferred_language`, `sender_role`, `delivery_state`, `char_length <= 2000`), and partial unique indexes (`customer_token_hash`, `idempotency_key`).
- **Stage 4B.2 Service (`features/conversations/{repository,service,state_machine,schemas}.py`):** Tenant-locked lifecycle state machine, row-locked `FOR UPDATE` writes, strict separation of internal notes (`conversation_notes`) from customer-visible messages (`conversation_messages`), phone/token redaction in message previews, `sending -> sent | failed` outbound message tracking, and atomic unread operator counter reset on takeover.
- **Stage 4B.3A Operator Auth & Conversation HTTP APIs *(uncommitted in working tree)*:**
  - Added `backend/app/features/auth/*`: `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me` using salted `scrypt` / `pbkdf2_sha256` password hashes and HS256 JWTs bound to `tid` (`tms_key_hash`). Fails closed (`HTTP 503`) if signing secret (`>= 32` chars) or demo operator configuration is missing.
  - Added `backend/app/features/conversations/router.py` exposing 10 operator-JWT-protected endpoints (`GET/POST /api/conversations`, detail, messages GET/POST, notes GET/POST, takeover, release, resolve).
- **Public Landing & Authenticated BFF Guard *(uncommitted in working tree)*:**
  - Replaced Coming Soon `/` with full public marketing page (`features/landing/*`, honest capabilities & illustrative preview) and `/login` (`features/auth/*`).
  - Protected `app/(dashboard)/layout.tsx` and ALL existing dashboard BFF routes (`/api/dashboard/summary`, `/api/ndr`, `/api/ndr/[caseId]`) with cookie-bound session verification (`parcelresq_op_session` dev / `__Host-parcelresq_op_session` prod, `HttpOnly`, `SameSite=Lax`, `Secure` in prod) while keeping `OPS_API_KEY` & `DELLIVERY_TMS_API_KEY` strictly server-side.
  - Hardened `validateSameOriginPostRequest()` in `frontend/lib/auth-server.ts` to reject `POST` auth/conversation requests when both `Origin` and `Referer` are absent (`HTTP 403 MISSING_ORIGIN_OR_REFERER`) and optionally pin `PARCELRESQ_APP_ORIGIN` with `PARCELRESQ_TRUST_PROXY`.
- **Stage 4B.3B Phases 1–3 *(uncommitted in working tree)*:** Added `frontend/lib/conversations-server.ts`, all 10 `/api/conversations*` BFF route handlers, client API/filters/formatters, and live `/conversations` + `/conversations/[id]` reading against FastAPI while keeping **all interactive operator mutation buttons (`Take Over`, `Release`, `Resolve`, `Send Operator Reply`, `Add Internal Note`) strictly disabled in read-only preview mode**.

---

## Stage 5.1 — Secure Amazon Bedrock Integration *(uncommitted in working tree)*

- **Provider & Model Selection:** Integrated Amazon Bedrock Runtime (`Converse` API) via `boto3==1.45.8` and `botocore==1.45.8`, targeting **Amazon Nova 2 Lite** via inference profile `global.amazon.nova-2-lite-v1:0` in `ap-south-1` (local CLI profile `parcelresq`; omits `AWS_PROFILE` in IAM-role production).
- **Isolated Module (`backend/app/integrations/llm/`):** Implemented `BedrockLLMClient` (`bedrock_client.py`), strict request/result Pydantic models (`schemas.py`), and 9 sanitized domain exceptions (`exceptions.py`).
- **Security Controls:** Lazy client initialization under a threading lock (no network/SDK calls on init); relies purely on default AWS SDK credential chain (never accepts or persists AWS keys in `.env` or code); strict bounds (`BEDROCK_MAX_INPUT_CHARS=12000`, `BEDROCK_MAX_OUTPUT_TOKENS=1200`, `temperature=0.0`); configurable connect/read timeouts (`5s`/`30s`) and standard retries (`3`); structured metadata-only logs (`provider`, `model_id`, `region`, `outcome`, `duration_ms`, `request_id`, `error_category`, `error_code` — **never prompts or completions**); expanded `RedactingFormatter` patterns for `AKIA`/`ASIA`/`AROA`/`AIDA` keys and `aws_secret_access_key` / `aws_session_token` headers.
- **Explicit Scope Boundary:** Stage 5.1 provides **only the isolated provider client**. No agent orchestrator, prompt template, structured extraction schema, PII tokenizer/de-tokenizer for LLM payloads, customer message processor, WhatsApp transport, or `/api/eval/*` endpoint has been implemented yet. Global inference routing (`global.amazon.nova-2-lite-v1:0`) may process requests outside India.
