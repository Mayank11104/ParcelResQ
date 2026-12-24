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
| **Stage 2: NDR Management** | **Done** | `shipments` and `ndr_cases` ORM models + Alembic migration (`70f35ecb1a32`); shared `NdrIngestionService` for paginated polling (`next_page` -> `null`) and defensive webhook hydration; strict tenant isolation via `tms_key_hash`; PII minimization; `GET /api/ndr`, `GET /api/ndr/{id}`, `POST /api/ndr/poll`, `POST /api/webhooks/tms` |
| **Stage 3: Recovery Management** | **Done** | Durable `tms_operations` and `customer_opt_outs` models + Alembic migration (`978893e6d221`); guarded 7-state `OperationStatus` FSM; atomic `PENDING -> IN_PROGRESS` claim; `request_fingerprint` conflict detection (`409`); deterministic rules engine (IST `today..+3`, Sunday exclusion, slots, 3-field address + live pincode check, promise & opt-out guards); `/api/recovery/{reattempt,address,prepaid,rto,opt-out}`, `/api/recovery/operations`, `/api/recovery/operations/{id}`, `/api/recovery/operations/{id}/reconcile` |
| **Stage 4: Conversations, LLM & Eval** | **Pending** | Multilingual customer agent (`en`, `hinglish`, `hi`, `ta`), `integrations/llm/`, 1-reminder cap, `/api/eval/conversations` hooks, 300-conversation eval harness |
| **Stage 5: Ops Console, Auth & Frontend UI** | **Pending** | Application auth & test logins, background polling scheduler, webhook token protection, Next.js `/dashboard`, `/ndr`, `/conversations`, `/recovery`, `/operations`, `/settings` |
| **Stage 6: Docs & Live Deployment** | **Pending** | `docs/discovery.md`, `docs/API.md`, final `ARCHITECTURE.md`, AI usage log, public live deployment |

---

## Repository Structure

```text
ParcelResQ/
├── docker-compose.yml              # PostgreSQL 17-alpine service + persistent volume
├── backend/
│   ├── alembic/                    # Async Alembic migrations (head: 978893e6d221)
│   ├── app/
│   │   ├── main.py                 # FastAPI app + lifespan + routers
│   │   ├── core/                   # Settings, async SQLAlchemy engine, redacting logging
│   │   ├── shared/                 # Enums, PII/key redaction, TenantContext dependencies
│   │   ├── integrations/
│   │   │   ├── dellivery_tms/      # TMS client, rate limiter, idempotency, reconciliation
│   │   │   └── llm/                # (Upcoming Stage 4)
│   │   └── features/
│   │       ├── ndr/                # Implemented (Stage 2)
│   │       ├── recovery/           # Implemented (Stage 3)
│   │       ├── conversations/      # (Upcoming Stage 4)
│   │       ├── evaluation/         # (Upcoming Stage 4)
│   │       └── operations/         # (Upcoming Stage 5)
│   ├── tests/                      # Unit, chaos, DB persistence, and fake TMS tests
│   ├── .env.example                # Placeholder environment variables
│   ├── requirements.txt
│   └── requirements-lock.txt
├── frontend/                       # Next.js 16 + Tailwind CSS v4 app shell
└── docs/
    ├── ARCHITECTURE.md             # Architecture notes & single-process limiter documentation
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

# Configure local environment (placeholders in .env.example; never commit .env)
copy .env.example .env

# Apply Alembic migrations
alembic upgrade head
```

### 3. Run Backend Server (Single-Worker Process)
> **Important:** Run strictly with `--workers 1` while using the in-memory `PerKeyRateLimiterRegistry` (see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)).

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

- **System:** `GET /api/health`
- **NDR Management:**
  - `GET /api/ndr` (filters: `status`, `reason_code`, `language`, `awb`, `page`, `per_page`)
  - `GET /api/ndr/{id}`
  - `POST /api/ndr/poll`
  - `POST /api/webhooks/tms` *(defensive hydration via TMS GET endpoints; `authenticity_verified: false`)*
- **Recovery Management:**
  - `POST /api/recovery/reattempt`
  - `POST /api/recovery/address`
  - `POST /api/recovery/prepaid`
  - `POST /api/recovery/rto`
  - `POST /api/recovery/opt-out`
  - `GET /api/recovery/operations` (filters: `awb`, `status`, `operation_type`, `page`, `per_page`)
  - `GET /api/recovery/operations/{operation_id}`
  - `POST /api/recovery/operations/{operation_id}/reconcile`

---

## Testing & Verification

Run the full offline backend test suite (uses `FakeDelliveryTMSTransport` and isolated `parcelresq_test` PostgreSQL DB):
```powershell
cd backend
.\venv\Scripts\pytest.exe -v
```
**Latest Verified Result:** `34 passed, 1 skipped` (`test_controlled_live_sandbox_smoke` skipped by default unless `RUN_LIVE_TMS_TESTS=1`).

Optional controlled live TMS sandbox smoke check (uses `backend/.env` credentials against isolated sandbox test NDRs):
```powershell
$env:RUN_LIVE_TMS_TESTS="1"
.\venv\Scripts\pytest.exe -v -m live_sandbox
```

---

## Security & Known Constraints

- **No Secrets in Git:** `backend/.env` is excluded via `.gitignore`; `backend/.env.example` contains placeholders only.
- **PII Minimization:** Raw customer phones, street `line1` addresses, and raw TMS API keys are never persisted in `shipments`, `ndr_cases`, `tms_operations`, or application logs.
- **Single-Worker Rate Limiter:** `PerKeyRateLimiterRegistry` enforces a 25 RPM safety cap per key in process memory (requiring `--workers 1`).
- **Pre-Deployment Items Remaining:** Automatic background polling scheduler, webhook token verification before public exposure, application-level Ops authentication (so the frontend never holds TMS keys), LLM/conversation orchestration, and live deployment.
