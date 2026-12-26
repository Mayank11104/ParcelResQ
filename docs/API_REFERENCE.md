# ParcelResQ — API Reference

This document specifies all **implemented FastAPI endpoints**, **implemented Next.js Backend-for-Frontend (BFF) route handlers**, and **consumed Dellivery TMS Sandbox APIs**, derived directly from router definitions, Pydantic schemas, and Next.js server handlers.

> **Note:** Legacy path `docs/API.md` redirects here as a short index pointer to prevent duplicate specifications. This `docs/API_REFERENCE.md` is the canonical, verified API reference. Planned hackathon evaluation endpoints (`/api/eval/*`) are documented explicitly as **NOT IMPLEMENTED**.

---

## 1. Authentication & Trust Summary

| Boundary | Scheme | Header / Mechanism | Missing Server Config Behavior | Source |
|---|---|---|---|---|
| **FastAPI Internal Ops & Recovery APIs** | Shared Ops secret + TMS key | `X-Ops-API-Key` + tenant via `X-TMS-API-Key` / `Bearer` / server `DELLIVERY_TMS_API_KEY` | `HTTP 503` fail-closed | `backend/app/shared/dependencies.py` |
| **FastAPI Operator APIs (`/api/conversations*`, `/api/auth/me`, `/api/auth/logout`)** | Operator HS256 JWT | `Authorization: Bearer <jwt>` (contains immutable `tid` tenant hash + `jti` checked against server revocation store) | `HTTP 503` fail-closed | `backend/app/features/auth/dependencies.py` |
| **FastAPI Customer Chat APIs (`/api/customer/*`)** | Opaque 256-bit customer token | `X-Customer-Token: <token>` header only (SHA-256 hash stored in `conversations.customer_token_hash`; `POST /api/customer/session` accepts body token once) | `HTTP 401` uniform `"Session expired or invalid"` / `HTTP 503` if encryption or tenant resolver unavailable | `backend/app/features/conversations/customer_security.py` |
| **FastAPI TMS Webhook** | Server ingest token | `X-Webhook-Token` (rejects `X-TMS-API-Key` / `Authorization` with `HTTP 403`) | `HTTP 503` fail-closed | `backend/app/shared/dependencies.py` |
| **Next.js Operator BFF Routes (`/api/auth/*`, `/api/dashboard/*`, `/api/ndr*`, `/api/conversations*`)** | `HttpOnly` cookie session + `SameSite=Lax` + strict `Origin`/`Referer` check (on `POST`) | Cookie: `parcelresq_op_session` (dev) or `__Host-parcelresq_op_session` (prod). Forwards backend JWT or server `OPS_API_KEY` server-to-server | `HTTP 401` (unauthenticated) / `HTTP 403` (origin/proxy) / `HTTP 503` (missing server config) | `frontend/lib/auth-server.ts`, `backend-proxy.ts`, `conversations-server.ts` |
| **Next.js Customer BFF Routes (`/api/customer/*`)** | `HttpOnly` customer cookie session + `SameSite=Lax` + strict `Origin`/`Referer` check (on `POST`/`DELETE`) | Cookie: `parcelresq_cust_session` (dev) or `__Host-parcelresq_cust_session` (prod). Zero Ops/TMS credentials; never returns raw token in JSON | `HTTP 401` (clears cookies) / `HTTP 403` (origin) / `HTTP 502`/`504`/`503` | `frontend/lib/customer-chat-server.ts` |

- Any credential supplied via URL query parameters (`token`, `webhook_token`, `ops_api_key`, `api_key`, `tms_api_key`, `auth`, etc.) is rejected with `HTTP 401`.
- FastAPI applies perimeter middleware (`backend/app/core/security_middleware.py`): explicit non-wildcard `CORSMiddleware` (`CORS_ALLOWED_ORIGINS`, default empty), `RequestSizeLimitMiddleware` (`65536` bytes default, `16384` bytes on `/api/customer*`, returning `HTTP 413`), and `SecurityHeadersMiddleware` (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`, `Cache-Control: no-store` on `/api/auth`, `/api/conversations`, and `/api/customer`).
- FastAPI applies a global sanitized `RequestValidationError` handler returning `HTTP 422` `{"detail": [{"loc", "msg", "type"}]}` without echoing raw submitted secrets or payloads.

---

## 2. Health & System Endpoints

| Layer | Method & Path | Auth | Response | Status |
|---|---|---|---|---|
| **FastAPI** | `GET /api/health` | Public | `{"status": "ok"}` (`200`) | Implemented (`backend/app/main.py`) |
| **Next.js BFF** | `GET /api/health` | Public | `{"ok": true\|false, "status": "ok"\|"degraded"\|"unavailable", "backendStatusCode": int\|null, "checkedAt": ISO}` (`200`, `Cache-Control: no-store`) | Implemented (`frontend/app/api/health/route.ts`, `backend-proxy.ts`) |

---

## 3. Operator Authentication Endpoints (`/api/auth/*`)

### FastAPI Endpoints (`backend/app/features/auth/router.py`)
1. **`POST /api/auth/login`** *(Public, query creds rejected, rate-limited: `10/5m` per IP hash, `5/5m` per username hash)*
   - **Body (`Strict`, `extra="forbid"`):** `{"username": str (1..120), "password": str (1..256)}`
   - **Response (`200`):** `{"access_token": str, "token_type": "bearer", "expires_in": int, "expires_at": datetime, "operator": {"authenticated": true, "operator_id", "username", "display_name", "tenant_scope"}}`
   - **Errors:** `401` invalid credentials (constant timing via dummy `scrypt`), `422` validation, `429` rate limited (`Retry-After`), `503` operator auth unconfigured.
2. **`POST /api/auth/logout`** *(Requires `Bearer` operator JWT)*
   - **Response (`200`):** `{"logged_out": true, "immediate_revocation": true, "revocation_mode": "server_jti_denylist", "detail": "..."}` *(in-memory single-process JTI denylist; resets on restart; valid for `--workers 1`)*
3. **`GET /api/auth/me`** *(Requires `Bearer` operator JWT; rejects revoked JTIs with `HTTP 401`)*
   - **Response (`200`):** `OperatorProfileResponse` (`authenticated: true`, `operator_id`, `username`, `display_name`, `tenant_scope: "tenant:<8hex>...<4hex>"`).

### Next.js BFF Auth Routes (`frontend/app/api/auth/*`, `frontend/lib/auth-server.ts`)
- **`POST /api/auth/login`:** Validates strict same-origin (`Origin`/`Referer` required; rejects missing with `403`), forwards credentials to FastAPI, stores JWT exclusively inside `HttpOnly` cookie, returns sanitized profile `{"authenticated": true, "operator": ...}` (**never exposes JWT in JSON**).
- **`POST /api/auth/logout`:** Enforces same-origin `POST` check, calls FastAPI `POST /api/auth/logout` when a cookie token exists, **always clears session cookie** (even if backend is unreachable), returns `LogoutResultPayload` documenting `immediateRevocation: false`.
- **`GET /api/auth/me`:** Reads cookie token, validates against FastAPI `GET /api/auth/me`, clears stale cookies on `401`/`403`, returns `{"authenticated": boolean, "operator": OperatorProfile | null}`.

---

## 4. Dashboard & Operations Endpoints (`/api/dashboard/*`)

1. **FastAPI `GET /api/dashboard/summary`** (`backend/app/features/operations/router.py`)
   - **Auth:** `X-Ops-API-Key` + Tenant (`get_tenant_context`).
   - **Query Params:** `recent_limit` (`1..20`, default `8`).
   - **Response (`200`, `DashboardSummaryResponse`):** `generated_at`, `ndr_summary` (`total_cases`, `open_cases`, `active_recovery_cases`, `terminal_cases`), `ndr_by_status`, `ndr_by_reason`, `recovery_summary` (`total_operations`, `succeeded_operations`, `failed_operations`, `unknown_pending_reconciliation_operations`, `in_progress_operations`, `pending_operations`, `reconciling_operations`, `cancelled_operations`), `recovery_by_status`, `recovery_by_type`, `recent_ndrs`, `recent_operations`.
2. **Next.js BFF `GET /api/dashboard/summary`** (`frontend/app/api/dashboard/summary/route.ts`)
   - **Auth:** Independently enforces operator cookie session (`requireOperatorSessionForRoute`), then forwards server-side `X-Ops-API-Key` (+ optional `X-TMS-API-Key`) to FastAPI (`authenticated-routes.ts`).
   - **Errors:** Mapped distinctly (`401`, `403`, `422`, `429` + `Retry-After`, `502`/`504`, `503`) with zero synthetic zeroes.

---

## 5. NDR Management & Webhook Endpoints (`/api/ndr*`, `/api/webhooks/tms`)

### FastAPI Endpoints (`backend/app/features/ndr/router.py`)

| Method & Path | Auth | Params / Body | Response (`200`) | Key Errors |
|---|---|---|---|---|
| `GET /api/ndr` | `X-Ops-API-Key` + Tenant | Query: `status`, `reason_code`, `language`, `awb` (exact), `eligibility` (`eligible`\|`ineligible`), `recovery_status` (`uncontacted`\|op status), `date_from`, `date_to`, `page`, `per_page` | `NdrCaseListResponse` (enriched with masked customer fields, `eligibility_status`, `eligibility_reason`, `recovery_status`, `conversation_id`) | `401`, `422`, `503` |
| `GET /api/ndr/{case_id}` | `X-Ops-API-Key` + Tenant | Path: `case_id` (`UUID`) | `NdrCaseDetailResponse` + masked `shipment` + `eligibility_status`/`reason` + `conversation_id` + `recent_operations` | `401`, `404`, `422`, `503` |
| `POST /api/ndr/poll` | `X-Ops-API-Key` + Tenant | Query: `status` (def `"open"`), `per_page` (`1..50`, def `50`) | `NdrPollSyncResponse` (`fetched_count`, `created_count`, `updated_count`, `status: "completed"`) | `401`, `429`, `502`, `503` |
| `POST /api/webhooks/tms` | `X-Webhook-Token` + Server-bound Tenant (`WEBHOOK_TMS_API_KEY` \| `DELLIVERY_TMS_API_KEY`) | Arbitrary JSON body containing `awb` (top-level or under `data`/`shipment`/`ndr`); triggers mandatory TMS GET hydration (`authenticity_verified: false`) | `WebhookIngestResponse` (`accepted: true`, `authenticity_verified: false`, `awb`, `hydrated_from_tms: true`, `created_count`, `updated_count`) | `401`, `403` (caller supplies TMS/Auth headers), `422` (no AWB / failed TMS hydration / unsafe link), `502`, `503` |

### Next.js BFF NDR Routes (`frontend/app/api/ndr/*`)
- **`GET /api/ndr`** & **`GET /api/ndr/[caseId]`:** Verify operator cookie session first, validate query params / UUID format, forward server `X-Ops-API-Key`, and **explicitly strip raw `payment_link` (`payment_link: null`, preserving `has_payment_link: boolean`)** in `sanitizeNdrDetailForBrowser()` before returning to the browser (`backend-proxy.ts`, `features/ndr/types.ts`). *(There are no frontend BFF routes for `/api/ndr/poll` or `/api/webhooks/tms`.)*

---

## 6. Conversations Endpoints (`/api/conversations*`)

### FastAPI Endpoints (`backend/app/features/conversations/router.py`)
All 12 endpoints strictly require **`Bearer` operator JWT** (`require_operator_auth`), deriving `tms_key_hash` solely from the JWT `tid` claim.

| Method & Path | Query / Body (`extra="forbid"`) | Response (`Status`) | Purpose & Notes |
|---|---|---|---|
| `GET /api/conversations` | Query: `status`, `human_takeover` (`bool`), `awb` (exact `1..64`), `page` (`>=1`), `per_page` (`1..100`) | `ConversationListApiResponse` (`200`) | Tenant-scoped paginated inbox |
| `POST /api/conversations` | Body: `{"ndr_case_id": UUID, "preferred_language"?: str}` | `ConversationCreateApiResponse` (`201` new / `200` existing) | Derives `shipment_id` & `awb` solely from NDR case; enforces `1:1` per case |
| `GET /api/conversations/{conversation_id}` | Path: `conversation_id` (`UUID`) | `ConversationDetailApiResponse` (`200`) | Metadata + masked `shipment_context` (excludes internal notes & tokens) |
| `GET /api/conversations/{conversation_id}/messages` | Query: `limit` (`1..200`, def `100`), `offset` (`>=0`) | `ConversationMessageListApiResponse` (`200`) | Decrypted chronological customer-visible messages only (`has_more`) |
| `POST /api/conversations/{conversation_id}/messages` | Header `Idempotency-Key` & Body `{"content": 1..2000, "language"?, "idempotency_key"?}` | `OperatorMessageCreateApiResponse` (`201`/`200`) | Encrypts content at rest (`MESSAGE_ENCRYPTION_KEY`) and persists operator message in `sending` delivery state |
| `GET /api/conversations/{conversation_id}/notes` | Query: `limit` (`1..200`), `offset` (`>=0`) | `ConversationNoteListApiResponse` (`200`) | Internal operator-only notes (`has_more`) |
| `POST /api/conversations/{conversation_id}/notes` | Body: `{"note": 1..2000}` | `ConversationNoteRecord` (`201`) | Author derived from JWT `display_name` |
| `POST /api/conversations/{conversation_id}/takeover` | Optional `{}` (`EmptyStrictApiRequest`) | `ConversationSummaryRecord` (`200`) | Row-locked takeover; clears `unread_operator_count` & revokes active customer token |
| `POST /api/conversations/{conversation_id}/release` | Optional `{}` (`EmptyStrictApiRequest`) | `ConversationSummaryRecord` (`200`) | Releases human takeover |
| `POST /api/conversations/{conversation_id}/resolve` | Optional `{}` (`EmptyStrictApiRequest`) | `ConversationSummaryRecord` (`200`) | Terminal irreversible transition to `resolved`; revokes active customer token |
| `POST /api/conversations/{conversation_id}/customer-session` | Optional `{"ttl_seconds"?: 300..259200}` | `CustomerSessionIssueResponse` (`200`, `Cache-Control: no-store`) | Issues 256-bit opaque customer token **once** (stores SHA-256 hash only; default `86400s`, max `72h`) |
| `POST /api/conversations/{conversation_id}/customer-session/revoke` | Optional `{}` (`EmptyStrictApiRequest`) | `CustomerSessionRevokeResponse` (`200`) | Immediately revokes active customer token |

### Next.js BFF Conversation Routes (`frontend/app/api/conversations/*`, `frontend/lib/conversations-server.ts`)
- All 10 matching routes are implemented under `frontend/app/api/conversations/`, translating the `HttpOnly` cookie JWT into `Authorization: Bearer <jwt>` and enforcing strict same-origin `POST` checks (`validateSameOriginPostRequest`).
- **UI Wiring Status:** Stage 4B.3B Phase 3 currently consumes **only the 4 read endpoints** (`GET /api/conversations`, detail, messages, notes) in `/conversations` and `/conversations/[id]`. The 6 BFF write routes exist and are tested, while **UI mutation buttons remain disabled** in Phase 3.

---

## 7. Recovery Management Endpoints (`/api/recovery/*`)

**FastAPI Endpoints (`backend/app/features/recovery/router.py`):** All 8 routes require **`X-Ops-API-Key` + Tenant (`get_tenant_context`)**. Write bodies inherit `StrictRequestModel` (`extra="forbid"`) and accept optional `Idempotency-Key` header (must agree with body `idempotency_key` if both given, else `400`). **No Next.js BFF routes exist for `/api/recovery/*` yet.**

| Method & Path | Request Body / Query | Deterministic Rules & Behavior |
|---|---|---|
| `POST /api/recovery/reattempt` | `{awb, ndr_case_id?, logical_id?, idempotency_key?, date (YYYY-MM-DD), slot, note?}` | IST `today..+3`, non-Sunday, `morning\|afternoon\|evening`, anti-promise check, not opted-out / not `RTO_CONFIRMED`; persists `PENDING`, claims `IN_PROGRESS`, executes TMS |
| `POST /api/recovery/address` | `{awb, ..., line1, landmark, pincode, city?}` | House/flat number (`\d` + len `>=5`), landmark (`>=2`), 6-digit pincode + live TMS `GET /v1/pincodes/{pincode}` serviceability check; redacts `line1` in DB ledger |
| `POST /api/recovery/prepaid` | `{awb, ndr_case_id?, logical_id?, idempotency_key?}` | Requires `payment_mode == "COD"`; validates returned HTTPS `<=255` payment link (`INVALID_PAYMENT_LINK` triggers `UNKNOWN_PENDING_RECONCILIATION`) |
| `POST /api/recovery/rto` | `{awb, ..., reason}` | Non-empty reason (`>=3` chars), anti-promise check, not `RTO_CONFIRMED` |
| `POST /api/recovery/opt-out` | `{awb, ndr_case_id?, logical_id?, idempotency_key?}` | Idempotent permanent opt-out; updates `shipments.opted_out=True` & inserts `customer_opt_outs` |
| `GET /api/recovery/operations` | Query: `awb?`, `status?`, `operation_type?`, `page` (`>=1`), `per_page` (`1..100`) | Paginated sanitized ledger list (`TmsOperationListResponse`) |
| `GET /api/recovery/operations/{operation_id}` | Path: `operation_id` (`UUID`) | Single tenant-scoped `TmsOperationResponse` (`404` if missing) |
| `POST /api/recovery/operations/{operation_id}/reconcile` | Path `operation_id`, optional body `{line1?, landmark?, pincode?, city?}` | Reconciles `UNKNOWN_PENDING_RECONCILIATION` or stale `IN_PROGRESS` (`>= 120s` enforced server-side) via `GET /v1/shipments/{awb}` |

---

## 8. Public Customer Chat APIs (`/api/customer/*`) & Hackathon Evaluation Hooks

### FastAPI Endpoints (`backend/app/features/conversations/customer_router.py`)
All routes strictly reject URL query credentials, cap request bodies at `16,384` bytes (`HTTP 413`), enforce strict `extra="forbid"` schemas, return zero internal UUIDs/tenant keys/notes/raw PII, and fail closed with uniform `HTTP 401 "Session expired or invalid"`. Tenant resolution (`app.state.tenant_resolver`) never falls back to a default TMS key (`HTTP 503` if unresolved).

| Method & Path | Auth & Rate Limits (`--workers 1`) | Body / Query | Response (`200`) | Behavior & Errors |
|---|---|---|---|---|
| `POST /api/customer/session` | Public (`20/60s` per IP hash) | `{"token": str (32..128)}` | `CustomerConversationContextResponse` | Validates SHA-256 hash & expiry; returns PII-minimized parcel reference + pending confirmation card (`401`, `422`, `429`) |
| `DELETE /api/customer/session` | `X-Customer-Token` | — | `{"revoked": true}` | Immediately revokes active customer session token (`401`) |
| `GET /api/customer/conversation` | `X-Customer-Token` | — | `CustomerConversationContextResponse` | Safe status, workflow stage, language, `human_takeover`, masked shipment summary, active pending confirmation (`401`) |
| `GET /api/customer/messages` | `X-Customer-Token` | Query: `limit` (`1..100`, def `50`), `offset` (`>=0`) | `CustomerMessagesListResponse` | Decrypted customer-visible messages only (zero internal notes); `503` if key missing or ciphertext tampered |
| `POST /api/customer/messages` | `X-Customer-Token` (`25/60s` IP, `12/60s` conv) | `{"content": 1..2000, "language"?: "en"\|"hi"\|"hinglish"\|"ta", "idempotency_key"?: 1..128}` | `CustomerMessageTurnResponse` | Runs `SecureConversationOrchestrator` (Phase 3 leases/fencing + `STOP` bypass + PII scrub + residency-gated AI fallback + duplicate short-circuit); `409` lease/idempotency conflict, `429`, `503` |
| `POST /api/customer/confirm` | `X-Customer-Token` (`10/60s` IP, `6/60s` conv) | `{"action_type", "expected_action_version", "expected_action_fingerprint", "expected_state_version", "canonical_payload", "idempotency_key"?}` | `CustomerConfirmActionResponse` | Executes strictly via Phase 3 `Tx2`/`Tx3` (`confirmed` \| `pending_reconciliation` \| `failed_escalated`; sanitized HTTPS payment link only on `confirmed`); `409` expired/stale/replay/takeover, `429`, `503` |

### Next.js Customer BFF Routes (`frontend/app/api/customer/*`, `frontend/lib/customer-chat-server.ts`)
- **`POST/DELETE /api/customer/session`**, **`GET /api/customer/conversation`**, **`GET/POST /api/customer/messages`**, **`POST /api/customer/confirm`**: Enforce strict same-origin `Origin`/`Referer` checks on mutations, store opaque tokens solely inside `HttpOnly` cookie (`parcelresq_cust_session` dev / `__Host-parcelresq_cust_session` prod), never expose raw tokens/Ops/TMS creds to browser JS, allowlist forwarded confirmation fields, and clear cookies on `401`.

### Evaluation Hooks (Gap Inventory)
| Endpoint | Status | Notes |
|---|---|---|
| `POST /api/eval/conversations` | **NOT IMPLEMENTED** | External HTTP evaluator hook (`ps.md`); gated by `Settings.enable_eval_hooks` |
| `POST /api/eval/conversations/{id}/messages` | **NOT IMPLEMENTED** | External HTTP evaluator hook (`ps.md`); offline evaluation harness is implemented in `app/features/evaluation/harness.py` |

## 9. Automation & Operations Admin Endpoints (`/api/automation/*`)

All routes (`backend/app/features/automation/router.py`) require **`X-Ops-API-Key` + Tenant (`get_tenant_context`)**, fail closed (`503` if unset), return `Cache-Control: no-store`, and enforce strict `extra="forbid"` request bodies.

| Method & Path | Purpose & Safety Guarantees |
|---|---|
| `POST /api/automation/backfill` | Start durable historical NDR backfill job (`per_page: 1..50`; `409` if active job exists for tenant+filter) |
| `GET /api/automation/backfill` / `/{job_id}` | List or inspect tenant-scoped backfill job checkpoints and counts |
| `POST /api/automation/backfill/{job_id}/pause` | Pause job safely while preserving `last_completed_page` and counters |
| `POST /api/automation/backfill/{job_id}/resume` | Resume paused/failed job from `last_completed_page + 1` |
| `POST /api/automation/backfill/{job_id}/run` | Execute bounded slice (`max_pages: 1..50`); crash-recoverable lease; zero auto-messaging |
| `POST /api/automation/poll/run` / `GET /poll/status` | Execute bounded non-overlapping poll cycle (`BACKGROUND` priority) or inspect checkpoint |
| `POST /api/automation/recovery/activate` | Explicit controlled activation (`max_items: 1..100`); checks kill switch, age, fresh TMS shipment, opt-out, takeover, and IST day limits |
| `GET /api/automation/recovery/decisions` | Audit log of `activated`/`skipped`/`rejected` reasons (zero PII) |
| `GET /api/automation/controls` / `POST /controls/{pause,resume}` | Inspect or update persistent PostgreSQL global/tenant kill switch (`global` overrides `tenant`) |
| `POST /api/automation/reminders/run` | Execute bounded reminder sweep (1 reminder max, IST quiet hours, `STOP`/takeover/reply cancel, unanswered escalation) |
| `POST /api/automation/reconcile/run` | Execute bounded `TmsOperationDispatcher` sweep (read-only GET before retry; exhaustion escalates linked conversation) |
| `POST /api/automation/maintenance/encrypt-legacy` | Bounded restartable legacy plaintext encryption backfill with round-trip verification (stops safely if key missing) |
| `POST /api/automation/maintenance/retention-purge` | Deletes expired resolved messages (`MESSAGE_RETENTION_DAYS`), skipping `legal_hold=true` and operational holds |
| `POST /api/automation/conversations/{conversation_id}/legal-hold` | Set/clear `legal_hold` on a tenant-scoped conversation |

Note: `POST /api/webhooks/tms` now also applies per-tenant/IP throttling (`WEBHOOK_RATE_LIMIT_RPM`, default `60` RPM -> `429` + `Retry-After`).

---

## 10. Phase 7 Integrated Product Endpoints & BFF Routes

### New FastAPI Endpoints (All Tenant-Isolated & `Cache-Control: no-store`)
- **`GET /api/analytics/summary`** (`X-Ops-API-Key` + Tenant, `operations/router.py`, `operations/analytics.py`): Query `date_from`, `date_to`, `reason_code`, `recovery_status`. Returns verified persisted metrics (`total_ndrs_received`, `eligible_ndrs`, `customers_contacted`, `customers_responded`, `customer_response_rate`, `customer_accepted_recovery`, `confirmed_tms_actions`, `reattempts_scheduled`, `prepaid_conversions_confirmed`, `address_corrections_confirmed`, `courier_attempts`, `delivered_shipments`, `verified_rto_avoided`, `failed_recoveries`, `avg_resolution_hours`, `by_reason`, `metric_definitions`).
- **`GET /api/operations/health`** (`X-Ops-API-Key` + Tenant, `operations/router.py`): Real DB latency ping, honest unprobed TMS status (`configured_unprobed`), `ndr_ingestion_state`, `dispatcher` counts, `reminder_worker` due count, latest `backfill`, `messaging_transport: "persisted_only"`, `ai.status: "residency_blocked"` when non-India-resident, durable kill switch state.
- **`GET /api/recovery/summary`** & **`GET /api/recovery/cases`** (`X-Ops-API-Key` + Tenant, `recovery/router.py`): Persisted lifecycle counts and batched joined NDR + Conversation + latest `TmsOperation` + `reconciliation_history` view (`awb`, `stage`, `operation_status`, `page`, `per_page`).
- **`POST /api/conversations/{conversation_id}/cancel-pending`** (`Bearer` operator JWT, `conversations/router.py`): Clears unexecuted pending confirmation & encrypted address draft; rejects with `HTTP 409` while `executing` or `awaiting_reconciliation`.

### New Next.js Authenticated BFF Routes (`frontend/lib/ops-api-server.ts`)
- `/api/analytics/summary` (`GET`)
- `/api/operations/health` (`GET`)
- `/api/recovery/{summary,cases,operations}` (`GET`) & `/api/recovery/operations/[operationId]/reconcile` (`POST`)
- `/api/automation/backfill` (`GET`, `POST`) & `/api/automation/backfill/[jobId]/[action]` (`POST` `pause`\|`resume`\|`run`)
- `/api/automation/controls` (`GET`) & `/api/automation/controls/[action]` (`POST` `pause`\|`resume`)
- `/api/automation/poll` (`GET`, `POST`) & `/api/automation/recovery/activate` (`POST`)
- `/api/conversations/[conversationId]/{cancel-pending,customer-session,customer-session/revoke}` (`POST`)

---

## 11. Consumed External Dellivery TMS Sandbox Endpoints (`/v1/*`)

Accessed solely by `backend/app/integrations/dellivery_tms/client.py` (`https://d2fx6o52qv8n2b.cloudfront.net`):

| Method & Path | Verified Usage in Client | Notes |
|---|---|---|
| `POST /v1/sandbox/tenants` | `create_sandbox_tenant()` | Unauthenticated tenant provisioning |
| `POST /v1/sandbox/ndr` | `create_sandbox_ndr()` | Creates isolated test NDR event (used in live test script) |
| `GET /v1/ndr` | `get_ndr_page()`, `get_ndr_by_awb()`, `fetch_all_ndrs()` | Paginated (`per_page <= 50`, `next_page: null` end marker) |
| `GET /v1/shipments/{awb}` | `get_shipment()`, `reconcile_write()` | Authoritative state & `timeline` verification |
| `GET /v1/pincodes/{pincode}` | `check_pincode()` | Returns `{pincode, valid, serviceable}` |
| `POST /v1/shipments/{awb}/reattempt` | `schedule_reattempt()` | Sends `Idempotency-Key`; returns `status="REATTEMPT_SCHEDULED"` |
| `POST /v1/shipments/{awb}/address` | `update_address()` | Updates address; does not auto-schedule reattempt |
| `POST /v1/shipments/{awb}/payment-mode` | `switch_to_prepaid()` | `{"mode": "prepaid"}`; returns `payment_link` |
| `POST /v1/shipments/{awb}/rto` | `confirm_rto()` | `{"reason"}`; returns `status="RTO_CONFIRMED"` |
| `POST /v1/shipments/{awb}/opt-out` | `register_opt_out()` | `{}`; sets `opted_out: true` |
| `POST /v1/webhooks` | `register_webhook()` | Implemented in TMS client (`{"url"}`); no active startup registration |
| `GET /health` | Documented in Stage 1 verification | Plain health check on TMS host *(not wrapped as client method)* |
