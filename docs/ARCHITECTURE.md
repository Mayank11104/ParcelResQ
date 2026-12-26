# ParcelResQ — System Architecture & Technology Stack

This document specifies the **current implemented architecture** of ParcelResQ as of **Stage 5.2B Phase 7**, including system boundaries, internal flows, state machines, architectural trade-offs, and verified technology stack versions. Planned Stage 5.2B Phase 8+ components are rendered explicitly with dashed connections and labeled `(Planned)`.

Cross-references: [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md) | [API_REFERENCE.md](API_REFERENCE.md) | [SECURITY_AUDIT.md](SECURITY_AUDIT.md) | [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md).

---

## 1. High-Level System Architecture

ParcelResQ is structured as a decoupled **Next.js 16 Frontend + BFF** backed by a **FastAPI Modular Monolith**, **PostgreSQL 17**, **Dellivery TMS Sandbox**, and **Amazon Bedrock (Nova 2 Lite)**.

```mermaid
flowchart LR
    OperatorBrowser["Operator Browser (Ops Console & Public Landing)"]
    CustomerBrowser["Customer Browser (/chat/:id UI Shell - Disconnected)"]

    subgraph Frontend["Next.js 16 App Router + BFF (:3000)"]
        PublicPages["Public Pages (/ & /login)"]
        DashPages["Protected Dashboard UI (/overview, /ndr, /conversations)"]
        PlaceholderPages["Placeholder Pages (/recovery, /operations, /analytics, /settings)"]
        BFF["Server BFF Proxy & Auth (/api/auth/*, /api/dashboard/summary, /api/ndr*, /api/conversations*, /api/health)"]
        ChatShell["Standalone Chat UI (/chat/[conversationId] - Preview/Unavailable)"]
    end

    subgraph Backend["FastAPI Modular Monolith (:8000, --workers 1)"]
        AuthMod["Auth Feature (/api/auth/*)"]
        OpsMod["Operations Feature (/api/dashboard/summary)"]
        NdrMod["NDR Management (/api/ndr*, /api/webhooks/tms)"]
        ConvMod["Conversations Feature (/api/conversations*)"]
        RecMod["Recovery Engine & Rules (/api/recovery/*)"]
        TmsInt["DelliveryTMSClient + 25 RPM Limiter"]
        LlmInt["BedrockLLMClient (Stage 5.1 Infrastructure)"]
        PlannedAgent["Agent Orchestrator + Customer Msg Processor (Planned Stage 5.2)"]
        PlannedEval["Evaluation Hooks (/api/eval/*) (Planned)"]
        PlannedPoller["Background Auto Poller (Planned)"]
    end

    DB[("PostgreSQL 17 (7 Tables, Composite Tenant FKs)")]
    TMS["Dellivery TMS Sandbox (d2fx6o52qv8n2b.cloudfront.net, 30 RPM)"]
    Bedrock["Amazon Bedrock Runtime (global.amazon.nova-2-lite-v1:0, ap-south-1)"]
    WebhookSender["Inbound TMS Webhooks"]

    OperatorBrowser -->|"HTTPS / Same-Origin Cookie"| PublicPages
    OperatorBrowser -->|"HttpOnly Cookie Session"| DashPages
    DashPages -->|"Same-Origin JSON"| BFF
    PublicPages -->|"POST /api/auth/login"| BFF
    BFF -->|"Bearer JWT or X-Ops-API-Key"| AuthMod
    BFF -->|"X-Ops-API-Key"| OpsMod
    BFF -->|"X-Ops-API-Key"| NdrMod
    BFF -->|"Bearer Operator JWT"| ConvMod

    WebhookSender -->|"X-Webhook-Token"| NdrMod
    OpsMod --> DB
    NdrMod --> DB
    NdrMod --> TmsInt
    ConvMod --> DB
    RecMod --> DB
    RecMod --> TmsInt
    TmsInt -->|"25 RPM, Idempotency-Key"| TMS
    LlmInt -->|"Boto3 Converse API"| Bedrock

    CustomerBrowser -.->|"Not Yet Connected"| ChatShell
    ChatShell -.->|"Planned Customer Token API"| PlannedAgent
    PlannedAgent -.->|"Planned Tool Orchestration"| ConvMod
    PlannedAgent -.->|"Planned Guarded Writes"| RecMod
    PlannedAgent -.->|"Planned Inference Calls"| LlmInt
    PlannedEval -.->|"Planned Evaluator Harness"| PlannedAgent
    PlannedPoller -.->|"Planned Periodic Sync"| NdrMod
```

---

## 2. Backend Architecture (Modular Monolith)

```mermaid
flowchart TB
    Main["backend/app/main.py (FastAPI + Lifespan + Sanitized 422 Handler)"]

    subgraph Core["app/core/"]
        Cfg["config.py (Settings + SecretStr)"]
        Db["database.py (AsyncEngine + Base)"]
        Log["logging.py (RedactingFormatter)"]
    end

    subgraph Shared["app/shared/"]
        Deps["dependencies.py (Ops/Webhook Auth + TenantContext)"]
        Sec["security.py (Hashing + PII Masking + HTTPS Payment Link)"]
        Enums["enums.py (OperationOutcomeState + RequestPriority)"]
    end

    subgraph Features["app/features/"]
        AuthF["auth/ (router, service, security HS256 JWT, schemas, dependencies)"]
        OpsF["operations/ (router, service, repository, schemas)"]
        NdrF["ndr/ (router, ingestion, repository, models, schemas)"]
        RecF["recovery/ (router, service, rules, state_machine, repository, models, schemas)"]
        ConvF["conversations/ (router, service, state_machine, repository, models, schemas, exceptions)"]
        EvalF["evaluation/ (Empty Placeholder Directory)"]
    end

    subgraph Integrations["app/integrations/"]
        TmsC["dellivery_tms/ (client, rate_limiter, idempotency, reconciliation, schemas, exceptions)"]
        LlmC["llm/ (bedrock_client, schemas, exceptions)"]
    end

    Main --> Core
    Main --> AuthF
    Main --> OpsF
    Main --> NdrF
    Main --> RecF
    Main --> ConvF

    NdrF --> Shared
    RecF --> Shared
    OpsF --> Shared
    AuthF --> Shared
    NdrF --> TmsC
    RecF --> TmsC
    RecF --> NdrF
    OpsF --> NdrF
    OpsF --> RecF
    ConvF --> NdrF
```

### Key Epistemic Separation & Single-Process Design
- **Three-Way API Boundary:** External Dellivery TMS (`/v1/*`), internal ParcelResQ (`/api/*`), and future evaluation hooks (`/api/eval/*`) never share routers or credentials.
- **Single-Process Rate Limiter Trade-Off:** `PerKeyRateLimiterRegistry` coordinates concurrent async callers via an in-process `asyncio.Lock` / `asyncio.Condition` sliding-window bucket (`25 RPM` cap per key) and a shared `429 Retry-After` pause timestamp without Redis. Consequently, **the backend must execute as a single worker process (`uvicorn ... --workers 1`)**. Horizontal scaling requires moving rate-limit state into Redis or an external coordinator.

---

## 3. Frontend & Backend-for-Frontend (BFF) Architecture

- **Framework & Design System:** Next.js `16.5.3` (`cacheComponents: true`, `partialPrefetching: true`, Turbopack), React `19.3.1`, TypeScript `^5`, Tailwind CSS `v4`, `lucide-react`, `Host Grotesk` (`400/500/600/700`), warm-neutral ML.ai Infinite tokens (`docs/DESIGN_SYSTEM.md`).
- **BFF Credential Isolation:** The browser never receives `OPS_API_KEY`, `DELLIVERY_TMS_API_KEY`, AWS credentials, or the raw operator JWT. Next.js server route handlers (`frontend/lib/{auth-server,backend-proxy,conversations-server,authenticated-routes}.ts`) hold server secrets in Node/Server runtime only and communicate with FastAPI over internal HTTP.
- **Current Screen Connectivity (Phase 7 Integrated Product):**
  - **Connected Live Modules:** `/` (public landing), `/login`, `/overview`, `/ndr` & `/ndr/[id]` (enriched with eligibility, recovery status, recent ops), `/recovery` (lifecycle overview, joined cases, takeover/cancel-pending/resolve/reconcile), `/operations` (honest DB/TMS/AI/transport health, backfill controls, polling trigger, durable global/tenant kill switches), `/analytics` (persisted verified SQL aggregates with strict epistemic separation), `/conversations` & `/conversations/[id]` (live `LiveOperatorActions` panel + one-time customer access code issue/revoke + static fixture preview preserved), `/settings` (read-only desk & safety summary).
  - **Customer Chat (`/chat/[conversationId]`):** Explicit `previewMode` on `/chat/session-preview` (labeled mock data, **zero** protected API calls); live session gate on `/chat/[id]` with Strict-Mode-safe single bootstrap, no infinite 401 retries, `HttpOnly` cookie BFF, confirmation card, `STOP`, and end-session button.

---

## 4. Authentication and Request Flow

```mermaid
sequenceDiagram
    participant U as "Operator Browser"
    participant N as "Next.js BFF & Layout Guard"
    participant F as "FastAPI Backend"

    U->>N: "POST /api/auth/login (Origin + credentials)"
    N->>N: "validateSameOriginPostRequest() -> 403 if missing/mismatch"
    N->>F: "POST /api/auth/login (JSON username/password)"
    F->>F: "Verify scrypt digest + sign HS256 JWT (tid=tms_key_hash)"
    F-->>N: "200 OK (access_token + operator profile)"
    N-->>U: "200 OK + Set-Cookie (__Host-parcelresq_op_session, HttpOnly, SameSite=Lax)"

    U->>N: "GET /overview or GET /api/dashboard/summary"
    N->>N: "verifyServerOperatorSession() -> GET /api/auth/me with Bearer JWT"
    F-->>N: "200 OK (OperatorProfile)"
    N->>F: "GET /api/dashboard/summary (X-Ops-API-Key + X-TMS-API-Key)"
    F-->>N: "200 OK (Tenant-scoped metrics)"
    N-->>U: "200 OK (No JWT or API keys exposed)"

    U->>N: "GET /api/conversations (or BFF route)"
    N->>F: "GET /api/conversations (Authorization: Bearer <cookie JWT>)"
    F->>F: "require_operator_auth -> derive tenant purely from JWT tid"
    F-->>N: "200 OK (Tenant-scoped conversations)"
    N-->>U: "200 OK"

    U->>N: "POST /api/auth/logout (Origin checked)"
    N->>F: "POST /api/auth/logout (stateless_expiry notice)"
    N-->>U: "Clear HttpOnly cookie + redirect /login"
```

---

## 5. NDR Ingestion and Recovery Operation Lifecycle

```mermaid
flowchart LR
    TMS["Dellivery TMS (/v1/ndr, /v1/shipments/{awb})"]
    Poll["POST /api/ndr/poll (Background Priority)"]
    WH["POST /api/webhooks/tms (Live Hydration Only)"]
    Upsert["Chunked pg_insert (<= 500 rows/chunk, masked PII)"]
    RecAPI["POST /api/recovery/{reattempt,address,prepaid,rto,opt-out}"]
    Rules["Deterministic Rules Engine (IST today..+3, No Sunday, Address+Pincode, Anti-Promise)"]
    Ledger[("tms_operations Ledger (PENDING)")]
    Claim["Atomic Claim (PENDING -> IN_PROGRESS)"]
    Exec["DelliveryTMSClient._execute_write (25 RPM, Idempotency-Key)"]
    Outcome{"TMS Write Outcome"}
    Success["CONFIRMED_SUCCESS -> SUCCEEDED + Sync Shipments/NdrCase/OptOut"]
    Fail["CONFIRMED_FAILURE -> FAILED (4xx Permanent Reject)"]
    Unknown["UNKNOWN_PENDING_RECONCILIATION (Timeout / 5xx Exhausted / Unsafe Link)"]
    Reconcile["POST /api/recovery/operations/{id}/reconcile (>= 120s stale gate)"]

    Poll --> TMS
    WH -->|"Extract AWB -> Mandatory GET"| TMS
    TMS --> Upsert
    Upsert --> RecAPI
    RecAPI --> Rules
    Rules -->|"Pass"| Ledger
    Ledger --> Claim
    Claim --> Exec
    Exec --> TMS
    Exec --> Outcome
    Outcome -->|"2xx + Valid Link"| Success
    Outcome -->|"Verified 401/403 or reattempt BAD_DATE/SUNDAY"| Fail
    Outcome -->|"409 / Undocumented 4xx / 404 / Timeout / 5xx Exhausted / Invalid Link"| Unknown
    Unknown -->|"Claim RECONCILING -> GET /v1/shipments/{awb} (next_retry_at backoff)"| Reconcile
    Reconcile -->|"Timeline/State Match"| Success
    Reconcile -->|"Still Unconfirmed"| Unknown
```

### Phase 2 Reliability Notes (Contract Classification, Dispatch & `Tx_STOP`)
- **Contract-Aware HTTP `4xx` Classification:** Enforced in both `DelliveryTMSClient` (`dellivery_tms/classification.py`) and `RecoveryService._persist_tms_outcome()`. Only `401`/`403` auth rejections and live-verified `POST /reattempt` `400`/`422` codes (`BAD_DATE`, `SUNDAY`) map to `CONFIRMED_FAILURE`; all `409`, `404`, undocumented `4xx`, exhausted `429`/`5xx`, timeouts, and invalid `payment_link` responses trigger read-only reconciliation and settle as `UNKNOWN_PENDING_RECONCILIATION` with durable `next_retry_at` backoff.
- **Durable Single-Process Operation Dispatcher (`recovery/dispatcher.py`):** PostgreSQL-backed `discover_unfinished_operations()` prioritizes `opt_out` rows, respects `next_retry_at` and the `120s` stale `IN_PROGRESS` gate, enforces single-winner claims outside HTTP I/O, caps automatic reconciliation via `audit_metadata["auto_retry_exhausted"]`, and stores `last_http_status` in `audit_metadata` so ambiguous `4xx`/`409` rows reconcile read-only without POST spam. Opt-in via `TMS_DISPATCHER_ENABLED=false` default.
- **Atomic Local-First `Tx_STOP` (`conversations/service.py`):** Detects explicit multilingual `STOP` commands before any future LLM step; commits `inbound STOP` + `TmsOperation(opt_out, PENDING)` + `CustomerOptOut` + `Shipment.opted_out=True` + conversation closure (`workflow_stage="closed_opt_out"`, `status="resolved"`, cleared/expired token, cleared encrypted draft & pending slots, released lease fields, incremented `state_version`, preserved `human_takeover`) + single `system` confirmation (`delivery_state="persisted"`) using global lock order `conversations -> tms_operations -> shipments` (deadlock-free) before calling Dellivery TMS.

---

## 6. Conversation Lifecycle (`Stage 4B.1–4B.3B`)

```mermaid
stateDiagram-v2
    [*] --> active : "Create from tenant NdrCase (1:1)"
    active --> awaiting_customer : "Outbound prompt recorded"
    active --> awaiting_operator : "Escalation / human_takeover=true"
    awaiting_customer --> active : "Customer activity"
    awaiting_customer --> awaiting_operator : "Escalation / human_takeover=true"
    awaiting_operator --> active : "Operator reply / release"
    awaiting_operator --> awaiting_customer : "Waiting on buyer"
    active --> resolved : "Terminal resolution"
    awaiting_customer --> resolved : "Terminal resolution"
    awaiting_operator --> resolved : "Terminal resolution"
    resolved --> [*] : "Immutable terminal state"
```

- **Message Delivery States (`MessageDeliveryState`):** Outbound operator/assistant messages start as `sending` and transition via `sending -> sent | failed` (retried from `failed -> sending`), never fabricating WhatsApp delivery confirmations. Inbound customer messages use `received`.
- **Takeover (`human_takeover` boolean):** Orthogonal flag on `conversations` allowing `assigned_operator` tracking and resetting `unread_operator_count` to `0` under row-level `FOR UPDATE` locking.
- **Internal Notes:** Stored strictly in `conversation_notes` (`conversations` schema) and omitted from `ConversationMessageListApiResponse` and `CustomerConversationView`.

---

## 7. Current Stage 5.1 LLM Integration Flow

```mermaid
flowchart LR
    Caller["Planned Caller: Agent Orchestrator (Planned Stage 5.2)"] -.->|"Unwired in Stage 5.1"| Entry
    Entry["BedrockLLMClient.agenerate_text / generate_text"]
    Validate["_validate_request() (non-empty string, <=12000 chars, <=1200 tokens)"]
    Init["_get_runtime_client() (Lazy threading.Lock + boto3.session.Session)"]
    Converse["client.converse(modelId='global.amazon.nova-2-lite-v1:0', temperature=0.0)"]
    BedrockSvc["Amazon Bedrock Runtime (ap-south-1 / Global Routing)"]
    Parse["_parse_converse_response() (BedrockGenerateTextResult)"]
    Log["Sanitized Metric Logs (duration_ms, request_id, outcome - ZERO Prompt/PII)"]

    Entry --> Validate --> Init --> Converse --> BedrockSvc --> Parse --> Log
```

---

### Stage 5.2B Phase 3 & Phase 4 — Concurrency Fencing & Secure AI Orchestration

- **Leases & Heartbeat (`conversations/leases.py`, `conversations/repository.py`):** Workers acquire a `45s` expiring row lease (`processing_lease_id`, `processing_lease_expires_at`) while monotonically incrementing `lease_generation`. `LeaseHeartbeat` renews every `15s` via standalone micro-transactions and flips `is_lost` on `0`-row renewals or errors. `fenced_update_conversation()` blocks protected identity/takeover/lease columns. `get_conversation_by_id(..., for_update=True)` uses `populate_existing=True` so locked re-reads never observe stale `expire_on_commit=False` identity-map attributes.
- **Global Lock Order & Atomic `Tx2`:** `Tx_STOP`, `Tx2` (`claim_pending_action_execution`), and `finalize_operation` follow `conversations -> tms_operations -> shipments`. `Tx2` requires `expected_state_version`, checks canonical JSON equality against persisted `pending_action_payload`, recomputes the SHA-256 fingerprint via `compute_pending_action_fingerprint()` (`constant_time_equals`), decrypts `pending_address_draft_ciphertext` inside `Tx2` for `address` actions (forbidding plaintext `pending_action_payload` addresses), validates the TMS request DTO prior to claiming `IN_PROGRESS`, checks shipment eligibility & `active_tms_operation_id`, and dispatches outside DB locks.
- **Exception Safety, Dispatcher Recovery & Fenced `Tx3`:** Unexpected errors during or after external dispatch (`DISPATCH_EXCEPTION`, `POST_DISPATCH_PERSIST_ERROR`) persist `UNKNOWN_PENDING_RECONCILIATION` with `suppress_auto_replay=True` (without raw exception strings). `TmsOperationDispatcher` reconciles abandoned `IN_PROGRESS` (`last_http_status is None`) and `suppress_auto_replay=True` operations read-only via `GET /v1/shipments/{awb}` without blind `POST` replays. Fenced `Tx3` never clobbers takeover or `STOP` state.
- **Phase 4 Secure AI Pipeline (`conversations/{pii,crypto,intent,policy,orchestrator}.py`):** `STOP` and opt-out suppression bypass LLM completely. Inbound non-`STOP` text runs through `scrub_customer_text()` (Unicode digit normalization + structured recognizers + metadata matching + EN/HI/Hinglish contextual detectors + fail-closed residual check), `BedrockIntentExtractor` (uses existing `BedrockLLMClient` with `system_prompt` XML delimiter isolation, prompt-injection detection, strict duplicate-key-rejecting JSON schema, and fail-closed `bedrock_require_regional_residency=True` gate), and `DeterministicPolicyEngine` (reusing `recovery.rules` + live TMS pincode check, bounded clarifications, anti-promise filtering). Confirmed address drafts use AES-256-GCM (`cryptography`) with dedicated `ADDRESS_DRAFT_ENCRYPTION_KEY` and AAD `(tms_key_hash, conversation_id, pending_action_version)`. No LLM output ever calls TMS directly.

### Stage 5.2B Phase 5 — Customer Chat APIs, Message Encryption & Perimeter Hardening

- **Opaque Customer Sessions (`conversations/customer_security.py`, `customer_router.py`):** Operators issue 256-bit CSPRNG URL-safe tokens (`POST /api/conversations/{id}/customer-session`), stored solely as SHA-256 hashes in `conversations.customer_token_hash` (default `24h`, max `72h`). Customer requests authenticate strictly via `X-Customer-Token` header (uniform `401 "Session expired or invalid"`; query params rejected) and revoke immediately on operator revoke, customer `DELETE /api/customer/session`, `STOP`, resolve, or takeover. `app.state.tenant_resolver` never falls back to a default TMS key (`HTTP 503` if unresolved).
- **Message Encryption at Rest (`conversations/message_crypto.py`, migration `c8d1f4e2a9b7`):** `conversation_messages.content` stores `msgenc:v1:<key_id_8hex>:<base64url(nonce_12 || ct || tag_16)>` using dedicated `MESSAGE_ENCRYPTION_KEY` (+ optional decrypt-only `MESSAGE_ENCRYPTION_PREVIOUS_KEYS`) with AAD `(tms_key_hash, conversation_id, sender_role)`. Rejects secret reuse and fails closed on missing/tampered keys. Legacy plaintext rows read safely with `is_legacy_plaintext=True`. Migration `c8d1f4e2a9b7` widens `ck_conv_messages_content_length` to `1..12288` (plaintext stays capped at `2000`).
- **Perimeter Hardening (`core/security_middleware.py`, `shared/rate_limit.py`, `features/auth/`):** Explicit non-wildcard `CORSMiddleware` (`CORS_ALLOWED_ORIGINS`), `RequestSizeLimitMiddleware` (`64 KB` default, `16 KB` on `/api/customer*`), `SecurityHeadersMiddleware` (`nosniff`, `DENY`, `no-referrer`, `Permissions-Policy`, `CSP default-src 'none'`, `no-store` on auth/conv/customer routes, HSTS in prod), login rate limiting (`10/5m` IP, `5/5m` username), customer rate limiting (`session`/`messages`/`confirm`), and `OperatorTokenRevocationStore` (JTI denylist). Rate limiters and the JTI denylist are **in-memory single-process stores** valid strictly for `--workers 1`; multi-worker scaling requires Redis or PostgreSQL backing.
- **Residency Fallback:** `BEDROCK_REQUIRE_REGIONAL_RESIDENCY=true` remains active; when AI is blocked/unavailable, customer chat stays usable via a safe fallback notice (`"Automated assistance is currently paused; a support specialist will assist you."`) without leaking PII to Bedrock.

### Stage 5.2B Phase 6 — Durable Automation, Historical Backfill & Evaluation

- **Historical Backfill (`features/automation/backfill.py`):** `HistoricalNdrBackfillManager` checkpoints page-by-page imports in `ndr_backfill_jobs` (partial unique active-job index + crash-recoverable lease + pause/resume + single bounded safety rescan on pagination drift/overlap). Uses `RequestPriority.BACKGROUND` on the shared 25 RPM limiter and **never** creates conversations, recovery operations, or customer messages.
- **Continuous Polling & Webhook Throttling (`features/automation/polling.py`, `features/ndr/router.py`):** `ContinuousNdrPoller` persists page checkpoints and lease state in `ndr_ingestion_state` (preventing overlapping polls and recovering missed pages after restart). Webhooks remain strictly GET-hydration-only and now enforce per-tenant/IP sliding-window throttling (`WEBHOOK_RATE_LIMIT_RPM=60`).
- **Controlled Recovery Queue & Kill Switch (`features/automation/recovery_queue.py`):** `RecoveryActivationService` strictly separates NDR ingestion from customer contact. Defaults off (`AUTOMATED_CONTACT_ENABLED=false`) and checks durable PostgreSQL kill switches (`automation_controls`; global always overrides tenant), IST day limits, NDR age cutoff (`MAX_NDR_AGE_HOURS=72`), fresh `GET /v1/shipments/{awb}` status, monotonic/cross-shipment opt-out, active recovery ops, and human takeover before recording every decision in `recovery_activation_decisions` and creating a `1:1` conversation with 1 scheduled reminder.
- **Durable Reminders (`features/automation/reminders.py`):** `DurableReminderWorker` enforces at most one bounded reminder per conversation (`conversation_reminder_attempts` `reminder_seq = 1` unique constraint), `Asia/Kolkata` quiet hours (`09:00–21:00 IST`), immediate cancellation on reply/`STOP`/takeover/resolve, token-validity checks, encrypted message persistence (`delivery_state='persisted'`), and unanswered post-reminder escalation to `awaiting_operator`.
- **Reconciliation History & Escalation (`features/recovery/{service,dispatcher}.py`):** Appends bounded sanitized reconciliation evidence entries (`<= 20`) to `tms_operations.audit_metadata["reconciliation_history"]`, never blindly replays uncertain POSTs, and escalates linked conversations to `awaiting_operator` (`handoff_reason='reconciliation_exhausted'`) when `auto_retry_exhausted=True`.
- **Retention & Legacy Encryption Backfill (`features/automation/maintenance.py`):** Validates `MESSAGE_ENCRYPTION_KEY` upfront (stops safely if missing), encrypts legacy plaintext rows in bounded verified batches with round-trip decryption checks (zero plaintext logs), and purges resolved messages older than `MESSAGE_RETENTION_DAYS=90` while strictly protecting `conversations.legal_hold=true`, active operational stages, `tms_operations`, and `customer_opt_outs`.
- **Offline Evaluation Harness (`features/evaluation/{dataset,harness}.py`):** Runs curated EN/HI/Hinglish/security scenarios through real PII scrubbing, mocked Bedrock intent extraction, and deterministic policy gates. Enforces security-first gating: any PII leak, unsafe action proposal, or false recovery authorization fails `security_passed`/`overall_passed` regardless of intent accuracy.
- **Opt-In Single-Process Lifecycle (`app/main.py`):** `TMS_DISPATCHER_ENABLED`, `NDR_POLLER_ENABLED`, and `REMINDER_WORKER_ENABLED` default to `false` and run cooperatively inside FastAPI's single-process lifespan (`--workers 1`). In-memory rate limiters and the JTI denylist reset on restart; Redis/PostgreSQL state sharing is required before multi-worker scaling.

---

## 8. Complete Technology Stack Inventory

Versions below were read directly from `backend/requirements.txt`, `backend/requirements-lock.txt`, `frontend/package.json`, `docker-compose.yml`, and `backend/.env.example`.

### Backend & Database Stack
| Technology / Package | Verified Version | Purpose | Where Used | Status |
|---|---|---|---|---|
| **Python** | `3.13.1` | Runtime (`backend/venv`) | Entire backend | Implemented |
| **FastAPI** | `0.168.4` | Async HTTP REST framework | `backend/app/main.py`, all routers | Implemented |
| **Uvicorn** | `0.58.0` | ASGI server (`--workers 1`) | Runtime server | Implemented |
| **Pydantic / pydantic-settings** | `2.14.4` / `2.16.4` | Strict DTO validation (`extra="forbid"`) & config | All schemas, `core/config.py` | Implemented |
| **SQLAlchemy (`[asyncio]`)** | `2.1.10` | Async ORM & PostgreSQL query builder | `core/database.py`, all repositories | Implemented |
| **asyncpg** | `0.32.0` | High-speed async PostgreSQL driver | Async DB pool & migrations | Implemented |
| **greenlet** | `3.5.6` | Async SQLAlchemy coroutine context bridge | Required by `sqlalchemy[asyncio]` | Implemented |
| **Alembic** | `1.20.1` | Schema migration manager (async engine) | `backend/alembic/` (`7` revisions, head `f2a9c4b7d1e3`) | Implemented |
| **HTTPX** | `0.29.0` | Async HTTP client for Dellivery TMS | `integrations/dellivery_tms/` | Implemented |
| **python-dotenv / python-multipart / cryptography** | `1.2.4` / `0.0.37` / `51.0.1` | Env loading, multipart support & AES-256-GCM draft encryption | `requirements.txt`, `conversations/crypto.py` | Implemented |
| **PostgreSQL (`postgres:17-alpine`)** | `17-alpine` | Primary transactional RDBMS & test DB | `docker-compose.yml` | Implemented |

### Cloud AI / LLM Stack
| Technology / Package | Verified Version | Purpose | Where Used | Status |
|---|---|---|---|---|
| **boto3 / botocore** | `1.45.8` / `1.45.8` | AWS SDK Bedrock Runtime client (`Converse`) | `backend/app/integrations/llm/bedrock_client.py` | Implemented (Stage 5.1) |
| **Amazon Bedrock / Amazon Nova 2 Lite** | `global.amazon.nova-2-lite-v1:0` | Managed foundation model via Converse API (`ap-south-1` / global inference profile) | `BedrockLLMClient` | Connected & Reported Verified; Not Wired to Conversations |

### Frontend Stack
| Technology / Package | Verified Version | Purpose | Where Used | Status |
|---|---|---|---|---|
| **Next.js** | `16.5.3` | App Router UI + server-side BFF routes (`cacheComponents: true`, Turbopack) | `frontend/` | Implemented |
| **React / React DOM** | `19.3.1` / `19.3.1` | UI rendering library | `frontend/` | Implemented |
| **TypeScript** | `^5` | Static type checking & test compilation | `tsconfig.json`, `tsconfig.test.json` | Implemented |
| **Tailwind CSS & `@tailwindcss/postcss` / `@tailwindcss/turbopack`** | `^4.3.3` / `^4.3.5` / `^4.3.3` | Utility styling & ML.ai Infinite `@theme` design tokens | `frontend/app/globals.css` | Implemented |
| **Host Grotesk (`next/font/google`)** | *(Google Font)* | Primary UI typeface (`400, 500, 600, 700`) | `frontend/app/layout.tsx` | Implemented |
| **Lucide React (`lucide-react`)** | `^1.96.0` | Consistent UI iconography | Layout, landing, dashboard, NDR, conversations, chat | Implemented |

### Testing, Infrastructure & Unimplemented Tooling
| Technology / Tool | Verified Version | Purpose | Where Used | Status |
|---|---|---|---|---|
| **pytest / pytest-asyncio / respx** | `9.2.0` / `1.5.0` / `0.23.1` | Backend unit & integration test suite | `backend/tests/` | Implemented |
| **Node.js `node --test` + Chrome CDP Scripts** | Node `^20` types / Chrome E2E scripts | Frontend component/BFF unit suite + live viewport scripts | `frontend/__tests__/`, `frontend/scripts/` | Implemented |
| **Docker Compose** | *(v2 Compose format)* | Local PostgreSQL container orchestration | `docker-compose.yml` | Implemented |
| **CI/CD (`.github/workflows`)** | — | Automated pipelines | Checked: `.github` absent | **Not Implemented** |
| **Redis / Celery / WhatsApp Business BSP SDK** | — | Distributed cache, task queues, live WA transport | Mentioned only in initial Stage 0 research | **Intentionally Excluded / Not Implemented** |
