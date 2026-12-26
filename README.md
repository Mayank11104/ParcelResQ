# ParcelResQ

**Turn failed deliveries into successful recoveries.**

An AI-assisted NDR (Non-Delivery Report) recovery platform that helps logistics teams reconnect with customers, resolve delivery failures, and execute verified recovery actions through a secure, auditable workflow.

> **Hackathon Problem Statement:** *Dellivery NDR Rescue — Save failed deliveries on WhatsApp.*

![Next.js 16.5.3](https://img.shields.io/badge/Next.js-16.5.3-000000?style=flat-square&logo=next.js)
![React 19.3.1](https://img.shields.io/badge/React-19.3.1-149ECA?style=flat-square&logo=react)
![FastAPI 0.168.4](https://img.shields.io/badge/FastAPI-0.168.4-009688?style=flat-square&logo=fastapi)
![PostgreSQL 17](https://img.shields.io/badge/PostgreSQL-17-4169E1?style=flat-square&logo=postgresql&logoColor=white)
![Python 3.13.1](https://img.shields.io/badge/Python-3.13.1-3776AB?style=flat-square&logo=python&logoColor=white)
![AWS Bedrock](https://img.shields.io/badge/AWS_Bedrock-Converse_API-FF9900?style=flat-square&logo=amazonaws)

- **Live Demo URL:** `https://[TODO: replace with public HTTPS URL after Phase 8E deployment]`
- **Demo Video:** `[TODO: add 3–5 minute walkthrough link]`

| Overview Console | Delivery Issues & Recovery | Customer Chat Interface |
|---|---|---|
| `[TODO: add screenshot — /overview]` | `[TODO: add screenshot — /ndr & /recovery]` | `[TODO: add screenshot — /chat/session-preview]` |

> **Transparency Note:** ParcelResQ is built as an end-to-end working platform backed by PostgreSQL 17 and Dellivery TMS sandbox contracts. Outbound customer messaging is currently **`persisted_only`** (stored locally in encrypted form — **not** connected to a live WhatsApp Business API/BSP yet). Automated outreach, polling, dispatch, and reminder workers default to **disabled**. Live Bedrock intent extraction is implemented behind a fail-closed regional residency guard and is pending final model evaluation (`in.moonshotai.kimi-k3.1` vs `deepseek.v3.2`).

---

## 1. The Problem

When a courier attempt fails, the shipment enters a **Non-Delivery Report (NDR)** state. Typical causes include:

- **Customer unavailability:** Nobody answered the door or phone at the time of delivery.
- **Address friction:** Missing apartment details, unclear landmarks, or unserviceable pincodes.
- **COD payment friction:** Customers lacking exact cash at delivery who would prefer to pay online.
- **Refusal or confusion:** Ambiguous delivery expectations leading to premature refusals.

If operations teams cannot resolve these issues quickly and accurately, shipments move to **Return to Origin (RTO)**—causing avoidable reverse-logistics handling, delayed fulfillment, poor customer experience, and heavy manual follow-up workload for support staff.

---

## 2. The Solution

ParcelResQ replaces ad-hoc manual calls and unsafe autonomous bots with a **closed-loop, auditable recovery workflow**:

1. **Detect an NDR:** Ingest failed delivery events via paginated Dellivery TMS polling, resumable historical backfill, or authenticated webhook triggers (hydrated via authoritative TMS `GET`).
2. **Retrieve shipment context:** Store minimized shipment metadata (masked phone, masked display name, city/pincode, payment mode, COD amount, attempt count) under strict tenant scoping.
3. **Determine eligibility:** Evaluate open status, shipment state, NDR age cutoff (`MAX_NDR_AGE_HOURS`), and monotonic customer opt-out records.
4. **Interact with the customer:** Provide a mobile-first, multilingual customer chat experience (`en`, `hi`, `hinglish`, `ta`) authenticated by short-lived opaque tokens stored in `HttpOnly` cookies (or isolated visual preview mode).
5. **Extract structured intent (AI):** Scrub customer text for PII first, then extract strictly typed JSON intents via Amazon Bedrock Runtime (`Converse` API) with prompt-injection defenses.
6. **Apply deterministic business rules:** Python policy code—not the LLM—validates IST delivery dates (`today..today+3`, excluding Sundays), slots, 3-field address rules + live TMS pincode serviceability, COD-only prepaid conversion, opt-outs, and prohibited promises.
7. **Request explicit confirmation:** Persist proposed actions with a canonical SHA-256 fingerprint, expiry, and `state_version` (address drafts are AES-256-GCM encrypted in PostgreSQL).
8. **Execute an authorized TMS action:** An atomic execution claim (`Tx2`) verifies lease fencing, payload integrity, takeover status, and eligibility before dispatching through `RecoveryService` using a durable `tms_operations` outbox and stable `Idempotency-Key`.
9. **Verify the result:** Reconcile ambiguous HTTP `4xx`/timeout/`5xx` outcomes via `GET /v1/shipments/{awb}` instead of blindly replaying mutations, updating `ndr_cases.ndr_status` only after authoritative confirmation.
10. **Escalate ambiguous outcomes:** Hand off low-confidence turns, prompt-injection detections, customer requests, exhausted reconciliation attempts, and `STOP` events cleanly to human operators.

---

## 3. Product Capabilities (Five Integrated Modules)

All five modules read and write from the **same tenant-isolated PostgreSQL 17 database** through authenticated FastAPI services and server-side Next.js BFF routes—no duplicate business logic or disconnected mock datasets.

| Module | Route(s) | Key Implemented Capabilities |
|---|---|---|
| **1. NDR Management** | `/ndr`, `/ndr/[id]` | Server-side pagination, exact-match AWB search, status/reason/language/date/eligibility filters, chunked idempotent upserts (`500` rows max/chunk), webhook ingestion with mandatory TMS hydration, masked PII, read-only payment-link flag, monotonic `opted_out` preservation |
| **2. Recovery Management** | `/recovery`, `/conversations/[id]` | 7-state `tms_operations` ledger (`PENDING -> IN_PROGRESS -> SUCCEEDED/FAILED/UNKNOWN_PENDING_RECONCILIATION/RECONCILING`), atomic confirmation claims (`Tx2`/`Tx3`), contract-aware `4xx` classification, read-only reconciliation triggers (`>= 120s` stale gate), live operator takeover/release/resolve/reply/notes/cancel-pending actions |
| **3. Operations Monitor** | `/operations`, `/settings` | Honest live DB latency (`SELECT 1`), unprobed courier API quota view (`25 RPM` cap), `residency_blocked` AI indicator, `persisted_only` messaging transport label, polling checkpoint, historical backfill job controls, retry/reconciliation queues, durable PostgreSQL global/tenant kill switches |
| **4. Analytics** | `/analytics`, `/overview` | Strict separation between **total NDRs**, **eligible**, **contacted**, **responded**, **customer accepted**, **confirmed TMS actions**, **reattempts scheduled**, **prepaid/address confirmed**, **delivered shipments**, **verified RTO avoided**, **failed recoveries**, and **avg resolution hours**—with built-in metric definitions so scheduled requests are never misreported as delivered rescues |
| **5. Customer Chat + AI** | `/chat/[conversationId]`, `/chat/session-preview` | Separate standalone mobile-first chat (no Ops chrome), `en`/`hi`/`hinglish`/`ta` UI, 7 customer journey layouts, opaque access-code exchange into `__Host-` `HttpOnly` cookie, immediate `STOP` bypass, `msgenc:v1:` AES-256-GCM encryption at rest, confirmation card, explicit visual preview mode (`0` protected API calls) |

---

## 4. System Architecture

```mermaid
flowchart LR
    TMS["Dellivery TMS Sandbox<br/>(/v1/ndr, /v1/shipments, /v1/pincodes)"]
    Customer["Customer Browser<br/>(/chat/[id], /chat/session-preview)"]
    Operator["Operator Browser<br/>(/overview, /ndr, /recovery,<br/>/conversations, /operations, /analytics)"]

    subgraph NextBFF["Next.js 16 Frontend & Server-Side BFF"]
        OpAuth["Operator Auth BFF<br/>(/api/auth/* — __Host- HttpOnly JWT)"]
        OpsBFF["Ops & Analytics BFF<br/>(/api/ndr, /recovery, /operations,<br/>/analytics, /automation, /conversations)"]
        CustBFF["Customer Chat BFF<br/>(/api/customer/* — __Host- HttpOnly Token)"]
    end

    subgraph FastAPI["FastAPI Backend (--workers 1)"]
        Ingest["NDR Ingestion & Poller<br/>(chunked upsert, backfill, webhook)"]
        ConvAPI["Conversation & Customer APIs<br/>(STOP bypass, lease heartbeat)"]
        Orchestrator["SecureConversationOrchestrator<br/>(PII scrub + strict JSON schema)"]
        Policy["DeterministicPolicyEngine<br/>(IST rules, pincode, opt-out)"]
        Recovery["RecoveryService & Dispatcher<br/>(Tx2/Tx3 claim, idempotency, reconcile)"]
        AnalyticsSvc["Analytics & Ops Health<br/>(authoritative SQL aggregates)"]
    end

    Bedrock["AWS Bedrock Runtime<br/>(Converse API — Residency Gate)"]
    PG[("PostgreSQL 17<br/>(Composite Tenant FKs,<br/>AES-256-GCM Ciphertext,<br/>tms_operations Outbox)")]

    TMS -->|"GET poll / hydrate"| Ingest
    Ingest --> PG
    Customer --> CustBFF --> ConvAPI
    Operator --> OpAuth & OpsBFF --> ConvAPI & Recovery & AnalyticsSvc
    ConvAPI --> Orchestrator
    Orchestrator -->|"Scrubbed text only<br/>(no tools, no raw PII)"| Bedrock
    Bedrock -->|"Strict JSON intent"| Orchestrator
    Orchestrator --> Policy
    Policy -->|"Pending confirmation<br/>(encrypted address draft)"| PG
    Customer -.->|"Explicit confirm"| CustBFF
    ConvAPI -->|"Atomic Tx2 claim"| Recovery
    Recovery --> PG
    Recovery -->|"Idempotent write / GET reconcile"| TMS
    AnalyticsSvc --> PG
```

---

## 5. AI Architecture (Why Safety Comes First)

ParcelResQ treats the LLM strictly as an **untrusted intent-extraction component**—never as an autonomous decision-maker:

| Stage | Component | Guarantee |
|---|---|---|
| **1. Pre-LLM Override** | `STOP` detection (`ConversationService`) | Multilingual `STOP` commands bypass PII scrubbing, Bedrock, and policy entirely; commit local-first atomic suppression before external TMS calls |
| **2. PII Scrubbing** | `conversations/pii.py` | Normalizes Unicode digits (Devanagari, Tamil, fullwidth) and redacts Indian phones, emails, pincodes, AWBs, UPI, PAN, Aadhaar-like numbers, Luhn cards, URLs, and contextual address clues; fails closed (`safe_for_llm=False`) when uncertain |
| **3. Structured Intent Extraction** | `conversations/intent.py` + `integrations/llm/bedrock_client.py` | Dedicated `system` prompt + XML-escaped `<untrusted_customer_message>` & `<untrusted_shipment_context>` blocks, zero tool bindings (`toolConfig` absent), duplicate-key-rejecting JSON parser (`extra="forbid"`), secret-leak & prohibited-promise checks |
| **4. Deterministic Policy Engine** | `conversations/policy.py` + `recovery/rules.py` | Authoritatively validates DB status, opt-out, takeover, IST date windows, Sunday exclusion, 3-field address completeness, live TMS pincode serviceability, and COD eligibility; LLM `confidence` never authorizes actions |
| **5. Explicit Confirmation** | `Tx2` (`claim_pending_action_execution`) | Recomputes canonical SHA-256 fingerprint from persisted `pending_action_payload`, checks `state_version`, expiry, lease fencing, takeover, and opt-out atomically before dispatch |
| **6. Execution & Verification** | `RecoveryService` + `TmsOperationDispatcher` | Single-path TMS writes with durable `tms_operations` outbox, contract-aware `4xx` classification, bounded backoff, and GET-based reconciliation on uncertain outcomes |

**Why no direct LLM tool calling?** A hallucinated or prompt-injected model cannot schedule deliveries, alter addresses, trigger RTO, promise refunds/discounts, or leak secrets because it holds **zero tools, zero database access, and zero API credentials**.

---

## 6. Security and Reliability Controls

All mechanisms below are implemented and covered by automated offline tests:

- **Hard Multi-Tenant Isolation:** Composite PostgreSQL foreign keys `(tms_key_hash, parent_id)` across all domain tables (`6ec6fb055bb9`, `112a6e7052ab`, `f2a9c4b7d1e3`), with tenant filtering on every query.
- **Credential Separation & Fail-Closed Auth:** Separate `OPS_API_KEY` (`X-Ops-API-Key`), `WEBHOOK_INGEST_SECRET` (`X-Webhook-Token`), `OPERATOR_AUTH_SECRET` (HS256 JWT + single-process JTI denylist), opaque 256-bit customer chat tokens (SHA-256 hashed, `<= 72h` TTL), and `DELLIVERY_TMS_API_KEY`—missing secrets return `HTTP 503`.
- **Browser Cookie & CSRF Hardening:** Production `__Host-parcelresq_op_session` and `__Host-parcelresq_cust_session` cookies (`HttpOnly`, `Secure`, `SameSite=Lax`, `Path=/`, never returned in JSON); strict `Origin`/`Referer` enforcement rejects missing headers (`403`).
- **Encryption at Rest (Zero Plaintext Fallback):** Dedicated, distinct 32-byte AES-256-GCM keys with AAD binding for `conversation_messages` (`msgenc:v1:...`, rotation via `MESSAGE_ENCRYPTION_PREVIOUS_KEYS`) and pending address drafts (`v1:...`).
- **HTTP Hardening & Rate Limiting:** Non-wildcard CORS allowlist (empty by default), `SecurityHeadersMiddleware` (`nosniff`, `DENY`, `no-referrer`, `CSP`, `no-store`, HSTS in production), `RequestSizeLimitMiddleware` (`64 KiB` / `16 KiB` customer), login/customer/webhook sliding-window limiters, and `25 RPM` `LIVE > BACKGROUND` TMS limiter.
- **Log Redaction & Input Validation:** `RedactingFormatter` masks Bearer tokens, API/AWS keys, and URL query strings; Pydantic `extra="forbid"` and sanitized `422` errors prevent echoing raw payloads.
- **Concurrency & Fencing:** Monotonic `lease_generation` + `LeaseHeartbeat` prevent stale workers from committing decisions or overwriting operator takeovers.
- **Residency Guard:** `BEDROCK_REQUIRE_REGIONAL_RESIDENCY=true` fails closed for unverified or cross-region non-India routes (`global.*`, `apac.*`).

---

## 7. Tech Stack

Verified directly from [backend/requirements-lock.txt](backend/requirements-lock.txt) and [frontend/package.json](frontend/package.json):

| Layer | Technologies & Verified Versions |
|---|---|
| **Frontend** | Next.js `16.5.3` (App Router, Turbopack, Cache Components), React `19.3.1`, TypeScript `5`, Tailwind CSS `4.3.3`, `lucide-react` `1.96.0`, `Host Grotesk` |
| **Backend** | Python `3.13.1`, FastAPI `0.168.4`, Uvicorn `0.58.0`, Pydantic `2.14.4`, `pydantic-settings` `2.16.4`, SQLAlchemy `2.1.10` (`[asyncio]`), `asyncpg` `0.32.0`, Alembic `1.20.1`, HTTPX `0.29.0`, `cryptography` `51.0.1`, Boto3 `1.45.8` |
| **Database** | PostgreSQL `17-alpine` (Docker Compose with persistent volume `postgres_data`, Alembic head `f2a9c4b7d1e3`) |
| **AI Provider** | Amazon Bedrock Runtime (`Converse` API via Boto3, lazy IAM/profile chain) |
| **Testing** | `pytest` `9.2.0`, `pytest-asyncio` `1.5.0`, `respx` `0.23.1`, Node built-in test runner (`node --test`), ESLint `10`, headless Chrome CDP E2E scripts |

---

## 8. Repository Structure

```text
ParcelResQ/
├── backend/
│   ├── alembic/versions/        # 7 linear migrations up to f2a9c4b7d1e3 (head)
│   ├── app/
│   │   ├── core/                # config, async database, logging redaction, security middleware
│   │   ├── shared/              # perimeter auth deps, rate limiters, payment-link/PII helpers
│   │   ├── integrations/
│   │   │   ├── dellivery_tms/   # async TMS client, 25 RPM limiter, 4xx classifier, reconciliation
│   │   │   └── llm/             # lazy Bedrock Converse client & India residency gate
│   │   └── features/
│   │       ├── auth/            # operator login, scrypt verification, HS256 JWT & JTI denylist
│   │       ├── ndr/             # models, chunked upserts, polling, hydrated webhook ingestion
│   │       ├── recovery/        # durable tms_operations ledger, rules, dispatcher, reconciliation
│   │       ├── conversations/   # persistence, leases, STOP, PII scrub, crypto, intent, policy, APIs
│   │       ├── automation/      # backfill, poller, activation kill switch, reminders, retention
│   │       ├── operations/      # dashboard summary, honest health, authoritative analytics
│   │       └── evaluation/      # deterministic 15-scenario safety & intent evaluation harness
│   └── tests/                   # 153 pytest cases (unit, PG integration, concurrency, security)
├── frontend/
│   ├── app/                     # App Router pages (/, /login, dashboard routes, /chat/[id], BFF /api/*)
│   ├── components/layout/       # collapsible sidebar, header, dashboard shell
│   ├── features/                # landing, auth, dashboard, ndr, recovery, operations, analytics, conversations, chat
│   ├── lib/                     # server-only BFF proxies, cookie/session & Origin/Referer helpers
│   ├── __tests__/               # 73 offline tests across 24 suites
│   └── scripts/                 # local live-auth & conversation Chrome CDP E2E helpers
├── docs/                        # architecture, API reference, DB schema, security audit, verification docs
└── docker-compose.yml           # local PostgreSQL 17 development container
```

---

## 9. Getting Started (Local Development)

### Prerequisites
- Python `3.13+`
- Node.js `20+` and `npm`
- Docker Desktop (for local PostgreSQL 17)

### 1. Start PostgreSQL 17
```cmd
docker compose up -d
```

### 2. Configure Backend & Run Migrations
```cmd
cd backend
venv\Scripts\activate.bat
pip install -r requirements.txt
copy .env.example .env
```
Populate `backend/.env` with your local PostgreSQL URL, sandbox TMS key, strong random perimeter/JWT secrets, an `scrypt` password hash for the demo operator, and **two distinct 32-byte encryption keys**:
```cmd
python -c "import secrets; print('MESSAGE_ENCRYPTION_KEY=' + secrets.token_urlsafe(32)); print('ADDRESS_DRAFT_ENCRYPTION_KEY=' + secrets.token_urlsafe(32))"
python -c "from app.features.auth.security import hash_operator_password; print(hash_operator_password('ChangeMe!123'))"
alembic upgrade head
```

### 3. Run Backend (Single Worker Required)
> **Important:** Run strictly with `--workers 1` while rate limiters, TMS RPM buckets, and the JWT JTI denylist reside in process memory.

```cmd
uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

### 4. Configure & Run Frontend
```cmd
cd frontend
npm install
copy .env.example .env
```
Set `PARCELRESQ_BACKEND_URL=http://127.0.0.1:8000` and matching `OPS_API_KEY` inside `frontend/.env`, then start:
```cmd
npm run dev
```

Open `http://127.0.0.1:3000`, sign in at `/login`, or inspect `/chat/session-preview` (isolated visual preview with zero protected API calls).

---

## 10. Configuration Reference

*(Variable names only — never commit real values. Full template: [backend/.env.example](backend/.env.example), [frontend/.env.example](frontend/.env.example).)*

| Group | Variables |
|---|---|
| **Backend Core & DB** | `APP_NAME`, `ENVIRONMENT`, `LOG_LEVEL`, `DATABASE_URL` |
| **Dellivery TMS** | `DELLIVERY_TMS_BASE_URL`, `DELLIVERY_TMS_API_KEY`, `TMS_RATE_LIMIT_RPM` (`25`), `TMS_REQUEST_TIMEOUT_SECONDS`, `TMS_MAX_RETRIES` |
| **Perimeter & Operator Auth** | `OPS_API_KEY`, `WEBHOOK_INGEST_SECRET`, `WEBHOOK_TMS_API_KEY`, `OPERATOR_AUTH_SECRET` (≥32 chars), `OPERATOR_TOKEN_TTL_SECONDS`, `DEMO_OPERATOR_ID`, `DEMO_OPERATOR_USERNAME`, `DEMO_OPERATOR_DISPLAY_NAME`, `DEMO_OPERATOR_PASSWORD_HASH`, `DEMO_OPERATOR_TENANT_KEY_HASH`, `CUSTOMER_SESSION_TTL_SECONDS` |
| **Encryption & Retention** | `MESSAGE_ENCRYPTION_KEY`, `MESSAGE_ENCRYPTION_PREVIOUS_KEYS`, `ADDRESS_DRAFT_ENCRYPTION_KEY`, `MESSAGE_RETENTION_DAYS` (`90`) |
| **AWS Bedrock** | `AWS_REGION` (`ap-south-1`), `AWS_PROFILE` *(dev only; unset on IAM-role EC2)*, `BEDROCK_MODEL_ID`, `BEDROCK_CONNECT_TIMEOUT`, `BEDROCK_READ_TIMEOUT`, `BEDROCK_MAX_ATTEMPTS`, `BEDROCK_MAX_INPUT_CHARS`, `BEDROCK_MAX_OUTPUT_TOKENS`, `BEDROCK_REQUIRE_REGIONAL_RESIDENCY` (`true`) |
| **HTTP Hardening** | `CORS_ALLOWED_ORIGINS` *(empty = no cross-origin)*, `TRUST_PROXY_HEADERS`, `MAX_REQUEST_BODY_BYTES`, `MAX_CUSTOMER_REQUEST_BODY_BYTES` |
| **Automation Controls** *(default `false`)* | `AUTOMATED_CONTACT_ENABLED`, `TMS_DISPATCHER_ENABLED`, `NDR_POLLER_ENABLED`, `REMINDER_WORKER_ENABLED`, `ENABLE_EVAL_HOOKS`, `MAX_NDR_AGE_HOURS` (`72`), `WEBHOOK_RATE_LIMIT_RPM` (`60`) |
| **Frontend Server-Only** | `PARCELRESQ_BACKEND_URL`, `OPS_API_KEY`, `DELLIVERY_TMS_API_KEY` *(optional)*, `PARCELRESQ_APP_ORIGIN`, `PARCELRESQ_TRUST_PROXY` |

---

## 11. Testing & Verification

Latest verified local runs executed against isolated PostgreSQL test database `parcelresq_test` (synthetic data; no live TMS mutations, customer messaging, or live Bedrock calls):

| Check | Command | Verified Result |
|---|---|---|
| **Backend Packaging** | `cd backend && venv\Scripts\python.exe -m pip check` | `No broken requirements found.` (`exit 0`) |
| **Backend Bytecode** | `cd backend && venv\Scripts\python.exe -m compileall -q app tests` | `exit 0` |
| **Alembic Migrations** | `cd backend && venv\Scripts\alembic.exe current` / `check` | `f2a9c4b7d1e3 (head)`, `No new upgrade operations detected.` (`exit 0`) |
| **Full Backend Suite** | `cd backend && venv\Scripts\python.exe -m pytest -v` | **`152 passed, 1 skipped in 44.38s`** (`153` collected; `test_controlled_live_sandbox_smoke` skipped unless `RUN_LIVE_TMS_TESTS=1`) |
| **Frontend TypeScript** | `cd frontend && npx tsc --noEmit` | `exit 0` |
| **Frontend ESLint** | `cd frontend && npm run lint` | `exit 0` (`0` errors, `0` warnings) |
| **Frontend Offline Tests** | `cd frontend && npm test` | **`73 passed, 0 failed, 0 skipped`** across `24` suites (`891.7529ms`) |
| **Frontend Prod Build** | `cd frontend && npm run build` | **`35/35` routes generated** (`exit 0`) |

> **Historical / Prior Phase Checks (Not Re-Run During This Commit Audit):** Phase 7 closure gate executed a live headless Chrome CDP E2E suite against isolated `parcelresq_test` covering `/chat/session-preview` isolation (`0` `/api/customer/*` calls), `__Host-` `HttpOnly` cookies, `msgenc:v1:` DB encryption at rest, session revocation (`401`), all 5 modules, and 8×8 responsive viewports (`320`–`1536px`, `0` overflows). See [docs/TESTING_AND_VERIFICATION.md](docs/TESTING_AND_VERIFICATION.md).

---

## 12. Deployment Status

- **Current Status:** **Local development & audit verified — not yet deployed to AWS EC2.**
- **Planned Target Architecture (Phase 8B–8F):** Single encrypted AWS EC2 instance (`t3.medium`, `ap-south-1`, `gp3` KMS volume + `2 GiB` swap), internal-only Docker Compose (`postgres:17-alpine` named volume + `--workers 1` FastAPI + Next.js 16 + Nginx/Caddy TLS), SSM Parameter Store (`SecureString`), least-privilege EC2 IAM Role, DuckDNS HTTP-01 Let's Encrypt HTTPS (with `X-Forwarded-For $remote_addr` overwrite), and daily encrypted `pg_dump` backups to S3.
- **Not Yet Added:** Production `Dockerfile`s, `.dockerignore`, `docker-compose.prod.yml`, Nginx/Caddy config, automated S3 backup cron, CloudWatch alarms, and public HTTPS hostname.

---

## 13. Known Limitations & Roadmap

- **Messaging Transport (`persisted_only`):** No external WhatsApp Business API / BSP is integrated yet; outbound messages persist locally in encrypted form without live delivery/read receipts.
- **Bedrock Model Selection Pending:** `BEDROCK_REQUIRE_REGIONAL_RESIDENCY=true` currently fails closed for all models until `in.moonshotai.kimi-k3.1` (India cross-region `ap-south-1`/`ap-south-2`; adapter must omit `temperature` and watch `reasoningContent` token budget) and `deepseek.v3.2` (pending account verification) are evaluated against the synthetic dataset.
- **Single-Worker Constraints:** Rate limiters, the operator JWT JTI denylist, and the 25 RPM TMS limiter live in process memory (`--workers 1` mandatory until backed by Redis/PostgreSQL).
- **Automation Flags Off by Default:** Continuous polling, durable dispatcher, reminder sweep, and automated contact remain disabled unless explicitly enabled.
- **Address-Draft Rotation:** `MESSAGE_ENCRYPTION_PREVIOUS_KEYS` supports zero-downtime key rotation for messages; `ADDRESS_DRAFT_ENCRYPTION_KEY` requires rotating during a window without active 30-minute drafts.
- **Next Steps:** Phase 8B (Dockerfiles, `.dockerignore`, prod Compose, reverse proxy) → Phase 8C (Bedrock model eval & adapter update) → Phase 8D–8F (EC2/IAM/SSM/HTTPS deployment, live security smoke checks, and S3 backup restore drill).

---

## 14. Suggested 3–5 Minute Demo Flow

1. **Problem & Public Entry (`/` → `/login`):** Introduce ParcelResQ and sign in via operator `HttpOnly` cookie session (zero browser tokens).
2. **Operational Command Center (`/overview` & `/ndr`):** Show live persisted NDR counts, exact-match AWB search, eligibility flags, masked customer PII, and read-only payment-link indicators.
3. **Recovery Safety & Reconciliation (`/recovery` & `/conversations/[id]`):** Highlight the durable `tms_operations` state machine, operator takeover/release/cancel-pending controls, internal note isolation, and zero blind mutation replays.
4. **Honest Ops & Strict Analytics (`/operations` & `/analytics`):** Point out transparent service posture (`residency_blocked`, `persisted_only`, default-paused kill switch) and strict metric definitions distinguishing *reattempt scheduled* from *verified RTO avoided*.
5. **Multilingual Customer Experience (`/chat/session-preview`):** Demonstrate EN/HI/Hinglish/TA journeys and explicit visual preview isolation (zero protected API calls).

---

## 15. Documentation Suite

Detailed engineering docs live under [`docs/`](docs/):
- [Architecture Overview](docs/ARCHITECTURE.md) · [API Reference](docs/API_REFERENCE.md) · [Database Schema](docs/DATABASE_SCHEMA.md)
- [Security & Reliability Audit](docs/SECURITY_AUDIT.md) · [Testing & Verification](docs/TESTING_AND_VERIFICATION.md) · [Implementation Status](docs/IMPLEMENTATION_STATUS.md)
- [Agent Orchestration Design](docs/stage52_agent_orchestration_design.md) · [Roadmap](docs/ROADMAP.md) · [Design System](docs/DESIGN_SYSTEM.md) · [Discovery Note](docs/discovery.md)

---

## 16. Team & Acknowledgements

- **Project Team:** `[TODO: add team member name(s) and roles]`
- **Track / Event:** `[TODO: confirm AccioJob hackathon cohort / track name]`
- **Built With:** Dellivery TMS Sandbox API, FastAPI, Next.js, PostgreSQL, and AWS Bedrock.
