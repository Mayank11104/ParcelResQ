# ParcelResQ

**Save Parcels. Reduce RTO. Restore Trust.**

AI-powered Non-Delivery Report (NDR) recovery and delivery orchestration platform built for **AccioJob India AI Open 2026** (Forward Deployed Engineer — Build Track, *Dellivery NDR Rescue*).

---

## Problem & Architecture Principle

ParcelResQ connects **Dellivery TMS** exception events with multilingual customer recovery workflows, deterministic policy validation, a durable PostgreSQL operation ledger, and an operations console with human takeover.

Core design separation:
- **External Dellivery TMS APIs (`/v1/*`):** Accessed exclusively through `backend/app/integrations/dellivery_tms/`.
- **Internal ParcelResQ APIs (`/api/ndr/*`, `/api/recovery/*`, `/api/health`):** Served by the FastAPI modular monolith.
- **Deterministic Authority:** Business rules (IST dates, Sunday exclusion, pincode serviceability, opt-out suppression, and no-promise safety checks) and durable write execution run deterministically in Python/PostgreSQL—never unrestricted in an LLM.

---

## Technology Stack

- **Frontend:** Next.js `16.5.3` (App Router, Turbopack), React `19.3.1`, TypeScript, Tailwind CSS v4, `Google Sans Flex`
- **Backend:** Python `3.13.1`, FastAPI, Pydantic v2, SQLAlchemy `2.1.10` (`[asyncio]`), `asyncpg`, Alembic, HTTPX
- **Database:** PostgreSQL `17-alpine` (Docker Compose with persistent named volume `postgres_data`)
- **Testing:** `pytest`, `pytest-asyncio`, `respx`, local `FakeDelliveryTMSTransport`

---

## Feature & Milestone Status

| Stage / Module | Status | Verified Capabilities |
|---|---|---|
| **Project Setup & Frontend Shell** | **Done** | Next.js + Tailwind v4 setup, `Google Sans Flex` typography, Coming Soon placeholder, `.gitignore` rules, feature-wise folder structure |
| **Stage 1: Dellivery TMS Integration** | **Done** | Verified live sandbox endpoints (`POST /v1/sandbox/tenants`, `GET /v1/ndr`, `GET /v1/shipments/{awb}`, `GET /v1/pincodes/{pincode}`, `POST /v1/shipments/{awb}/{reattempt,address,payment-mode,rto,opt-out}`, `POST /v1/webhooks`, `POST /v1/sandbox/ndr`); single-process 25 RPM safety cap with `LIVE` > `BACKGROUND` priority; `429 Retry-After`; retries for `5xx` and TCP resets; deterministic `Idempotency-Key`; timeline reconciliation; credential redaction |
| **Stage 1.5: Database Connectivity** | **Done** | Docker Compose `postgres:17-alpine`, `sqlalchemy[asyncio]` + `greenlet`, explicit `DATABASE_URL` validation (no insecure fallback credentials) |
| **Stage 2: NDR Management** | **Done** | `shipments` and `ndr_cases` ORM models + Alembic migration (`70f35ecb1a32`); shared `NdrIngestionService` for paginated polling (`next_page` -> `null`) and defensive webhook hydration; chunked `pg_insert` batching (`500` rows/chunk, capped below `asyncpg`'s `32,767` param limit) with atomic transaction rollback; strict tenant isolation via `tms_key_hash`; PII minimization; `GET /api/ndr`, `GET /api/ndr/{id}`, `POST /api/ndr/poll`, `POST /api/webhooks/tms` |
| **Stage 3: Recovery Management** | **Done** | Durable `tms_operations` and `customer_opt_outs` models + Alembic migration (`978893e6d221`); guarded 7-state `OperationStatus` FSM; atomic `PENDING -> IN_PROGRESS` claim; `request_fingerprint` conflict detection (`409`); deterministic rules engine (IST `today..+3`, Sunday exclusion, slots, 3-field address + live pincode check, promise & opt-out guards); `/api/recovery/{reattempt,address,prepaid,rto,opt-out}`, `/api/recovery/operations`, `/api/recovery/operations/{id}`, `/api/recovery/operations/{id}/reconcile` |
| **Stage 3.5 (B1): Auth & Webhook Security** | **Done** | Mandatory fail-closed (`503`) server credentials with constant-time validation: `X-Ops-API-Key` (`OPS_API_KEY`) for Ops/recovery routes and `X-Webhook-Token` (`WEBHOOK_INGEST_SECRET`) for webhooks; strict credential separation (TMS keys cannot authorize Ops; webhook rejects client-supplied tenant headers `403`); removed untrusted JSON webhook fallback (hydration-only); enforced `>= 120s` stale threshold inside service/repository with no request override |
| **Stage 3.5 (B2): DB FKs, Validation & Link Safety** | **Done** | `SEC-012` PostgreSQL composite tenant FKs across `shipments`, `ndr_cases`, `tms_operations`, and `customer_opt_outs` with preflight checks (`6ec6fb055bb9`, preserving `ON DELETE SET NULL (ndr_case_id)`); `SEC-018` Pydantic `extra="forbid"` (`StrictRequestModel`) + sanitized HTTP `422` errors while keeping TMS responses extra-tolerant; `SEC-020` HTTPS `<= 255`-char payment-link validation, `UNKNOWN_PENDING_RECONCILIATION` (`INVALID_PAYMENT_LINK`) with read-only check & replay suppression, output sanitization, and query-param log redaction |
| **Stage 4: Conversations, LLM & Eval** | **Pending** | Multilingual customer agent (`en`, `hinglish`, `hi`, `ta`), `integrations/llm/`, 1-reminder cap, `/api/eval/conversations` hooks, 300-conversation eval harness |
| **Stage 5: Ops Console, Scheduler & UI** | **Pending** | End-user Ops UI session auth, automatic background polling scheduler, Next.js `/dashboard`, `/ndr`, `/conversations`, `/recovery`, `/operations`, `/settings` |
| **Stage 6: Docs & Live Deployment** | **Pending** | Stage 3.5 B3 network/header hardening, `docs/discovery.md`, `docs/API.md`, final `ARCHITECTURE.md`, AI usage log, public live deployment |

---

## Repository Structure

```text
ParcelResQ/
├── docker-compose.yml              # PostgreSQL 17-alpine service + persistent volume
├── backend/
│   ├── alembic/                    # Async Alembic migrations (head: 6ec6fb055bb9)
│   ├── app/
│   │   ├── main.py                 # FastAPI app, sanitized 422 handler, lifespan, routers
│   │   ├── core/                   # Settings, async SQLAlchemy engine, redacting logging
│   │   ├── shared/                 # Auth deps, HTTPS link validator, PII/query redaction
│   │   ├── integrations/
│   │   │   ├── dellivery_tms/      # TMS client, rate limiter, idempotency, reconciliation
│   │   │   └── llm/                # (Upcoming Stage 4)
│   │   └── features/
│   │       ├── ndr/                # Implemented (Stage 2 + chunking + Stage 3.5)
│   │       ├── recovery/           # Implemented (Stage 3 + Stage 3.5)
│   │       ├── conversations/      # (Upcoming Stage 4)
│   │       ├── evaluation/         # (Upcoming Stage 4)
│   │       └── operations/         # (Upcoming Stage 5)
│   ├── tests/                      # Unit, chaos, security, DB constraint & fake TMS tests
│   ├── .env.example                # Placeholder environment variables
│   ├── requirements.txt
│   └── requirements-lock.txt
├── frontend/                       # Next.js 16 + Tailwind CSS v4 app shell
└── docs/
    ├── ARCHITECTURE.md             # Limiter, idempotency, and perimeter trust documentation
    ├── API.md                      # (Upcoming)
    └── discovery.md                # (Upcoming)
```

---

## Local Setup & Commands

### 1. Start PostgreSQL
```powershell
docker compose up -d
```

### 2. Backend Setup & Migrations
```powershell
cd backend
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Configure local environment (never commit .env):
# Set DATABASE_URL, DELLIVERY_TMS_API_KEY, OPS_API_KEY, and WEBHOOK_INGEST_SECRET
copy .env.example .env

# Apply Alembic migrations (current head: 6ec6fb055bb9)
alembic upgrade head
```

### 3. Run Backend Server (Single-Worker Process)
> **Important:** Run strictly with `--workers 1` while using the in-memory `PerKeyRateLimiterRegistry` (see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)). Missing `OPS_API_KEY` or `WEBHOOK_INGEST_SECRET` fails closed with HTTP `503`.

```powershell
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1 --reload
```

### 4. Frontend Dev Server (Placeholder Shell)
```powershell
cd frontend
npm install
npm run dev
```

---

## Implemented Backend Endpoints

- **System (Public):** `GET /api/health`
- **NDR Management:**
  - `GET /api/ndr` *(requires `X-Ops-API-Key`; tenant scoped via `X-TMS-API-Key` or server `DELLIVERY_TMS_API_KEY`; filters: `status`, `reason_code`, `language`, `awb`, `page`, `per_page`)*
  - `GET /api/ndr/{id}` *(requires `X-Ops-API-Key`)*
  - `POST /api/ndr/poll` *(requires `X-Ops-API-Key`)*
  - `POST /api/webhooks/tms` *(requires `X-Webhook-Token`; rejects `X-TMS-API-Key` / `Authorization` with `403`; hydrates strictly via TMS GET endpoints and enforces HTTPS `payment_link` validation; `authenticity_verified: false`)*
- **Recovery Management** *(all require `X-Ops-API-Key`; strict JSON schema validation `extra="forbid"`)*:
  - `POST /api/recovery/reattempt`
  - `POST /api/recovery/address`
  - `POST /api/recovery/prepaid`
  - `POST /api/recovery/rto`
  - `POST /api/recovery/opt-out`
  - `GET /api/recovery/operations` *(filters: `awb`, `status`, `operation_type`, `page`, `per_page`)*
  - `GET /api/recovery/operations/{operation_id}`
  - `POST /api/recovery/operations/{operation_id}/reconcile`

---

## Testing & Verification

Run the full offline backend test suite (uses `FakeDelliveryTMSTransport` and isolated `parcelresq_test` PostgreSQL DB):
```powershell
cd backend
.\venv\Scripts\pytest.exe -v
```
**Latest Verified Result:** `53 passed, 1 skipped` (`test_controlled_live_sandbox_smoke` skipped by default unless `RUN_LIVE_TMS_TESTS=1`).

Optional controlled live TMS sandbox smoke check (uses `backend/.env` credentials against isolated sandbox test NDRs):
```powershell
$env:RUN_LIVE_TMS_TESTS="1"
.\venv\Scripts\pytest.exe -v -m live_sandbox
```

---

## Security & Known Constraints

- **No Secrets in Git:** `backend/.env` is excluded via `.gitignore`; `backend/.env.example` contains placeholders only. Logs mask credential headers, `Bearer` tokens, API keys, and URL query strings (`?[REDACTED_QUERY]`).
- **Database & Tenant Isolation:** Tenant scoping (`tms_key_hash`) is enforced both in repository queries and at the PostgreSQL layer via composite foreign keys (`6ec6fb055bb9`), preventing cross-tenant row links even on direct SQL writes.
- **PII & Payment-Link Safety:** Raw customer phones, street `line1` addresses, and raw TMS API keys are never persisted in `shipments`, `ndr_cases`, `tms_operations`, or application logs. Payment links require exact `https://` URLs (`<= 255` chars, zero credentials), and unsafe links never trigger blind retries or falsely mark `SUCCEEDED`.
- **Single-Worker Rate Limiter:** `PerKeyRateLimiterRegistry` enforces a 25 RPM safety cap per key in process memory (requiring `--workers 1`).
- **Remaining Pre-Deployment Items:** Automatic background polling scheduler, end-user Ops login/session layer (for frontend UI consumption without exposing TMS keys), B3 network/CORS/security-header hardening, Stage 4 LLM/eval pipeline, and live deployment.
