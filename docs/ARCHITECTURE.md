# ParcelResQ — Architecture Notes (Updated Incrementally by Milestone)

## Current Milestone: Dellivery TMS Integration Foundation

ParcelResQ isolates all external Dellivery TMS Sandbox communication inside `backend/app/integrations/dellivery_tms/`, completely separate from internal ParcelResQ APIs and hackathon evaluation endpoints.

### Epistemic Separation of Contracts & Decisions

| Category | Details |
|---|---|
| **Confirmed by Challenge & Live Sandbox** | Endpoints (`/v1/sandbox/tenants`, `/v1/ndr`, `/v1/shipments/{awb}`, `/v1/shipments/{awb}/{reattempt,address,payment-mode,rto,opt-out}`, `/v1/pincodes/{pincode}`, `/v1/webhooks`, `/v1/sandbox/ndr`), `Bearer` auth (`401`), `30 RPM` per-key ceiling (`429 + Retry-After`), random `5xx` & TCP connection resets, `Idempotency-Key` deduplication on writes, IST `today..today+3` non-Sunday reattempt dates, `address` update leaving `status="NDR"` & `next_attempt=null`, `payment-mode` returning `payment_link`, `rto` returning `RTO_CONFIRMED`, `opt-out` returning `opted_out: true`. |
| **Not Yet Verified Live** | Inbound `ndr.created` webhook JSON payload and signature headers (no public callback endpoint attached yet); exact `RTO` timeline event string on `GET /v1/shipments/{awb}`. |
| **Our Engineering Decisions** | Single backend process deployment, `25 RPM` safety cap, priority scheduling (`LIVE` evaluation/recovery requests preempt `BACKGROUND` polling), exponential backoff + jitter on `5xx`/transport failures, 3-state `OperationOutcomeState` (`confirmed_success`, `confirmed_failure`, `unknown_pending_reconciliation`), and PostgreSQL for durable feature persistence. |

### Single-Process Rate Limiter Limitation (No Redis)

- **Design Choice:** `PerKeyRateLimiterRegistry` coordinates all concurrent async requests sharing a given `tms_api_key` using an in-process `asyncio.Lock` / `asyncio.Condition` sliding-window bucket (`25 RPM` safety cap, leaving headroom below the `30 RPM` TMS limit) and a shared `429 Retry-After` pause timestamp.
- **Why No Redis:** Avoiding Redis eliminates extra infrastructure during the 5-day hackathon deployment while reliably protecting single-process concurrency.
- **Known Limitation & Scaling Path:** Because the rate-limit state resides in process memory, the initial hackathon deployment **must run as a single backend worker process** (e.g., `uvicorn ... --workers 1`). Scaling horizontally across multiple backend workers or replicas would allow combined traffic per API key to exceed `30 RPM` unless `PerKeyRateLimiterRegistry` is swapped for a Redis-backed shared limiter.

### Write Reliability, Idempotency & Reconciliation

1. Every mutation (`reattempt`, `address`, `payment-mode`, `rto`, `opt-out`) builds a deterministic `Idempotency-Key` from `(operation_type, awb, logical_id, canonical_payload)` and reuses that exact key across bounded retries on `5xx` or network resets/timeouts.
2. Permanent client/validation rejections (`400`, `401`, `403`, `404`, `409`, `422`) return `confirmed_failure` immediately without retrying.
3. If transient retries exhaust (e.g., lost response after server commit), the client queries `GET /v1/shipments/{awb}` and inspects shipment state and `timeline` via `reconcile_shipment_operation()`. Only an unambiguous match promotes the result to `confirmed_success`; otherwise it returns `unknown_pending_reconciliation` so downstream workflows never falsely tell a customer an action succeeded.
4. Recovery reconciliation enforces a `>= 120s` stale `IN_PROGRESS` threshold inside the service/repository boundary with no per-request override.

### Perimeter Authentication & Webhook Trust Assumptions (Stage 3.5 Phase B1)

- **Strict Credential Separation:** Operations endpoints (`/api/ndr*`, `/api/recovery/*`) require `X-Ops-API-Key` (`OPS_API_KEY`), inbound TMS webhooks (`POST /api/webhooks/tms`) require `X-Webhook-Token` (`WEBHOOK_INGEST_SECRET`), and Dellivery TMS outbound calls use `DELLIVERY_TMS_API_KEY` (or explicit `X-TMS-API-Key` / `Bearer` tenant scope **only after** `X-Ops-API-Key` succeeds). Client-supplied TMS API keys never grant Ops authorization, Ops keys never authorize webhooks, webhook tokens never authorize Ops operations, and missing server-side `OPS_API_KEY` or `WEBHOOK_INGEST_SECRET` fails closed with `HTTP 503`.
- **Single-Tenant Webhook Binding Trust Assumption:** `POST /api/webhooks/tms` trusts one configured `WEBHOOK_INGEST_SECRET` bound explicitly on the server to `WEBHOOK_TMS_API_KEY` (or `DELLIVERY_TMS_API_KEY`). Client-supplied `X-TMS-API-Key` or `Authorization` headers on webhook requests are rejected (`HTTP 403`) so webhook callers cannot select arbitrary tenants. Supporting multi-tenant webhooks later requires per-tenant secrets or server-mapped tenant callback paths.
- **No Unhydrated Webhook Fallback:** Webhook payloads only supply the trigger AWB; authoritative NDR and shipment state must hydrate from Dellivery TMS `GET /v1/ndr?awb=...` and `GET /v1/shipments/{awb}` before any DB persistence (`authenticity_verified` remains `false`).
