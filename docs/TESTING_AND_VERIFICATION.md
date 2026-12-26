# ParcelResQ — Testing and Verification Report

This report documents exact **independently verified test runs** executed during this audit alongside **historical stage results (`REPORTED`)** for live external services (Bedrock Runtime, Dellivery TMS sandbox, and headless Chrome E2E runs). **No live TMS mutations or live Bedrock invocations were executed during this documentation audit.**

---

## 1. Current Independently Verified Results

After starting existing container `parcelresq-postgres` via `docker compose up -d` (preserving volumes and data), database connectivity and both full offline test suites were executed cleanly:

| Check | Exact Command Executed | Result Status | Observed Output |
|---|---|---|---|
| **PostgreSQL 17 Connectivity Check** | Python SQLAlchemy `SELECT current_database(), current_user, version()` | **VERIFIED (Stage 5.2B Phase 3)** | `DB=parcelresq USER=parcelresq VERSION=PostgreSQL 17.12 on x86_64-pc-linux-musl, compiled by gcc (Alpine 15.2.0) 15.2.0, 64-bit` |
| **Full Offline Backend Pytest Suite** | `cd backend; .\venv\Scripts\python.exe -m pytest -v` *(without `RUN_LIVE_TMS_TESTS`)* | **VERIFIED (Phase 7 Closure Gate)** | **`153` collected: `152 passed, 1 skipped in 72.14s`** (`FULL_PYTEST_EXIT=0`; full suite re-run cleanly after Phase 7 test assertion fix) |
| **Stage 5.2B Phase 7 Integration Suite** | `cd backend; .\venv\Scripts\pytest.exe -v tests/test_stage52b_phase7.py` *(via full suite)* | **VERIFIED (Phase 7 Closure Gate)** | **`1 passed`** (`FULL_PYTEST_EXIT=0`; covers auth guards, NDR eligibility filter, strict analytics separation & tenant isolation, recovery summary/cases isolation, honest ops health reporting `residency_blocked`/`persisted_only`/`configured_unprobed`, `cancel-pending` success + `409` while executing) |
| **Stage 5.2B Phase 6 Target Suite** | `cd backend; .\venv\Scripts\pytest.exe -v tests/test_stage52b_phase6.py` *(via full suite)* | **VERIFIED (Stage 5.2B Phase 6)** | **`8 passed`** (pagination/dedup/pause/resume/crash/shift/429/5xx, polling concurrency/restart/webhook dedup & 429, recovery kill switch/stale age/fresh checks, reminders `STOP`/takeover/reply/dedup/handoff, abandoned `IN_PROGRESS` reconciliation & exhaustion escalation, legacy message encryption backfill & retention/legal hold, evaluation harness & security-overrides-intent, automation API Ops auth & `no-store`) |
| **Stage 5.2B Phase 5 Target Suite** | `cd backend; .\venv\Scripts\pytest.exe -v tests/test_stage52b_phase5.py` *(via full suite)* | **VERIFIED (Stage 5.2B Phase 6)** | **`4 passed`** (re-verified inside Phase 6 full suite) |
| **Operator Auth Target Suite** | `cd backend; .\venv\Scripts\pytest.exe -v tests/test_operator_auth.py` *(via full suite)* | **VERIFIED (Stage 5.2B Phase 6)** | **`3 passed`** (re-verified inside Phase 6 full suite) |
| **Stage 5.2B Phase 4 Target Suite** | `cd backend; .\venv\Scripts\pytest.exe -v tests/test_stage52b_phase4.py` *(via full suite)* | **VERIFIED (Stage 5.2B Phase 6)** | **`8 passed`** (re-verified inside Phase 6 full suite) |
| **Stage 5.2B Phase 3 Target Suite** | `cd backend; .\venv\Scripts\pytest.exe -v tests/test_stage52b_phase3.py` *(via full suite)* | **VERIFIED (Stage 5.2B Phase 6)** | **`11 passed`** (re-verified inside Phase 6 full suite) |
| **Stage 5.2B Phase 2 Target Suite** | `cd backend; .\venv\Scripts\pytest.exe -v tests/test_stage52b_phase2.py` *(via full suite)* | **VERIFIED (Stage 5.2B Phase 6)** | **`15 passed`** (re-verified inside Phase 6 full suite) |
| **Alembic Migration Revision & Drift Check** | `alembic current`; `alembic check` *(dev DB `parcelresq`)* | **VERIFIED (Phase 7 Closure Gate)** | `f2a9c4b7d1e3 (head)`; `No new upgrade operations detected.` (`ALEMBIC_EXIT=0`; `conversations.legal_hold` + 6 automation tables) |
| **Local Encryption Keys & Crypto Round-Trip** | `git check-ignore -v backend/.env`; `Settings()` + AES-256-GCM round-trip/fail-closed script | **VERIFIED (Phase 7 Closure Gate)** | `backend/.gitignore:80:.env`; distinct 32-byte `MESSAGE_ENCRYPTION_KEY` & `ADDRESS_DRAFT_ENCRYPTION_KEY` configured (values never printed); `MESSAGE_CRYPTO_ROUNDTRIP=PASS`, `ADDRESS_CRYPTO_ROUNDTRIP=PASS`, missing-key fail-closed `PASS`, key-reuse rejection `PASS`, previous-key rotation support `True` (`CRYPTO_CHECK_EXIT=0`) |
| **Stage 5.1 Bedrock + Security Subset** | `cd backend && .\venv\Scripts\pytest.exe -v tests/test_bedrock_client.py tests/test_security_and_config.py` | **VERIFIED** | **`23 passed in 3.76s`** (`15` Bedrock cases + `8` Security/Config cases; all `23` also passed inside Phase 5 full suite) |
| **Frontend Offline Test Suite** | `cd frontend; npm test` | **VERIFIED (Phase 7 Closure Gate)** | **`73 passed, 0 failed, 0 skipped`** across `24` suites (`1858.6799ms`, `FE_TEST_EXIT=0`; includes `5` new tests in `phase7-integration.test.tsx`) |
| **Frontend Typecheck, Lint & Production Build** | `npx tsc --noEmit`; `npm run lint`; `npm run build` | **VERIFIED (Phase 7 Closure Gate)** | Exit `0` for all three (`0` lint errors/warnings; **`35/35` routes generated**; `FE_TSC_EXIT=0`, `FE_LINT_EXIT=0`, `FE_BUILD_EXIT=0`) |
| **Built Frontend Bundle Secret Scan** | PowerShell scan across `frontend/.next/static/**` | **VERIFIED (Phase 7 Closure Gate)** | `29` built files scanned against `8` `.env` secret keys/values -> `KEY_NAME_HITS=0`, `SECRET_VALUE_HITS=0` (`BUNDLE_SCAN_EXIT=0`) |
| **Live Headless Chrome CDP E2E & 8×8 Responsive Matrix** | `node scratch/phase7_browser_e2e.mjs` *(isolated `parcelresq_test`, production `next start`, FastAPI, real Chrome CDP)* | **VERIFIED (Phase 7 Closure Gate)** | **`E2E_EXIT=0`** (`59s`): `/chat/session-preview` banner shown + **`0` `/api/customer/*` calls**; live `/chat/<id>` initial `401` stopped after `1` GET (no loop), invalid token `401`, valid token set **`__Host-parcelresq_cust_session` (`HttpOnly`, `Secure`, `SameSite=Lax`, hidden from `document.cookie`)**, sent synthetic message encrypted as `msgenc:v1:` (`plaintext_leaked_in_db=false`), reload decrypted message, `End session` revoked (`401`); operator login set **`__Host-parcelresq_op_session` (`HttpOnly`, `Secure`, `SameSite=Lax`)** -> `/overview`; all 5 modules verified on persisted data; **`64/64` viewport checks (`8` routes × `320, 375, 430, 568, 768, 1024, 1280, 1536px`) -> `0` overflows, `0` console errors** |
| **Python Packaging Consistency** | `cd backend && .\venv\Scripts\python.exe -m pip check` | **VERIFIED (Pre-Phase 1)** | `No broken requirements found.` (no dependency changes in Phase 5) |
| **Python Bytecode Compilation & Diff Check** | `cd backend; .\venv\Scripts\python.exe -m compileall -q app tests`; `git diff --check` | **VERIFIED (Phase 7 Closure Gate)** | Exit code `0` for both (`COMPILE_EXIT=0`, `GIT_CHECK_EXIT=0`; `LF/CRLF` warnings only; no `pyproject.toml`, `ruff`, or `mypy` configured in `backend/`) |

### Environment Blocker Resolution Note
- During the initial read-only audit pass, `parcelresq-postgres` (`com.docker.service`) was stopped on the host and local TCP port `5432` was blocked inside the sandboxed shell, causing the `48` PostgreSQL-dependent pytest cases to error on fixture setup (`48 passed, 1 skipped, 48 errors`).
- Starting the existing Docker Compose service (`docker compose -f docker-compose.yml up -d`) without resetting volumes or databases restored `parcelresq-postgres` (`PostgreSQL 17.12`), after which all **`96` offline backend tests passed (`0` failures, `0` errors)** and `1` live sandbox test was intentionally skipped.

---

## 2. Reconciliation of Stage 5.1 Test Counts (`8` vs `15` vs `23` vs `97`)

Earlier reports referenced `23` Stage 5.1 tests while initial file summaries referenced `15` Bedrock tests. Both counts are accurate and refer to **distinct test scopes**:

| Scope | Test Function Count (`def test_*`) | Collected Pytest Cases | Explanation |
|---|---|---|---|
| **Bedrock Integration (`tests/test_bedrock_client.py`)** | `8` functions | **`15` cases** | `test_malformed_and_empty_model_responses_rejected` uses `@pytest.mark.parametrize` across `8` malformed/empty payload inputs (`8` inputs + `7` other functions = `15` cases) |
| **Security & Config (`tests/test_security_and_config.py`)** | `8` functions | **`8` cases** | Includes `7` Stage 1–3.5 redaction/config/validation tests plus `1` Stage 5.1 AWS key/token redaction test (`test_sec01_redact_sensitive_text_masks_aws_keys_and_tokens`) |
| **Combined Stage 5.1 Target Run (`test_bedrock_client.py` + `test_security_and_config.py`)** | `16` functions | **`23` cases** | Reported as `23 passed` in Stage 5.1 (`15 + 8 = 23`), confirmed now: **`23 passed in 3.76s`** |
| **Complete Backend Suite (`tests/`)** | — | **`97` cases** | **`96` offline cases passing + `1` optional live TMS sandbox smoke test skipped by default** (`96 passed, 1 skipped in 22.86s`) |

---

## 3. Backend Test Inventory (`backend/tests/`)

| Test File | Collected Cases | Test Category | Database (`parcelresq_test`) | Live Network Required | Current Status | What It Covers |
|---|---|---|---|---|---|---|
| `tests/test_bedrock_client.py` | `15` *(8 funcs)* | Unit / Security / Provider Errors | No (mock boto3 session/client) | No | **VERIFIED (`15/15` passed)** | Lazy init, `ap-south-1` & `global.amazon.nova-2-lite-v1:0` Converse call, prompt `> 12k` & `max_tokens > 1200` rejection, boolean token rejection, malformed outputs (`8` cases), AWS `ClientError`/timeout mappings, prompt-free logging |
| `tests/test_security_and_config.py` | `8` | Unit / Security | No | No | **VERIFIED (`8/8` passed)** | `SecretStr` repr hiding, `redact_sensitive_text`, `redact_headers`, `constant_time_equals`, `RedactingFormatter`, HTTPS `<=255` payment link validation, query-param redaction, AWS key/token masking |
| `tests/test_rate_limiter.py` | `3` | Unit / Concurrency | No | No | **VERIFIED (`3/3` passed)** | 25 RPM sliding-window cap across 30 concurrent callers, `LIVE` > `BACKGROUND` preemption, `429 Retry-After` pause |
| `tests/test_dellivery_tms_client.py` | `13` | Integration (`FakeDelliveryTMSTransport`) | No | No | **VERIFIED (`13/13` passed)** | Paginated fetch (`next_page: null`), `401` handling, `5xx` & transport retries, `429 Retry-After`, `Idempotency-Key` consistency, timeout -> `GET /shipments/{awb}` reconciliation & `unknown_pending_reconciliation`, address/prepaid/rto/opt-out contracts |
| `tests/test_operator_auth.py` | `3` | Unit / Security | No | No | **VERIFIED (`3/3` passed)** | `scrypt`/`pbkdf2_sha256`, fail-closed `503`, HS256 JWT issuance/verification/expiry, `/api/auth/{login,logout,me}`, tenant scope masking, `tid` cross-tenant `403` |
| `tests/test_recovery_management.py` | `19` | Unit (`6`) + PG Integration (`13`) | Yes (`13` DB tests) | No (`FakeDelliveryTMSTransport`) | **VERIFIED (`19/19` passed)** | 7-state FSM, IST `today..+3` & Sunday rules, address + pincode serviceability, anti-promise guards, atomic claim, `409` fingerprint conflicts, local DB crash after TMS success -> reconciliation, `>= 120s` stale gate, `SEC-012`/`018`/`020`, NDR status sync without `ndr_case_id` |
| `tests/test_ndr_management.py` | `19` | PG Integration + Auth | Yes | No (`FakeDelliveryTMSTransport`) | **VERIFIED (`19/19` passed)** | Alembic table/constraint checks, paginated polling, chunked `2,050`-row batch upsert, hydration-only webhooks (`422` on failure), tenant isolation, restart persistence, fail-closed `X-Ops-API-Key`/`X-Webhook-Token` auth, **Phase 1 monotonic `Shipment.opted_out` truth table (`F+F`, `F+T`, `T+F`, `T+T`) + repeated refreshes** |
| `tests/test_conversation_persistence.py` | `10` | DB Schema & Constraints | Yes | No | **VERIFIED (`10/10` passed)** | Migration head `f2a9c4b7d1e3` (`-> c8d1f4e2a9b7 -> 29bc7a35d542 -> 112a6e7052ab -> 6ec6fb055bb9`), legacy row survival, downgrade refusal guard, `alembic check` zero drift, Phase 1 `Conversation` fields/CHECKs/partial indexes, composite `active_tms_operation_id` FK & `ON DELETE SET NULL`, 8-state backward-compatible `delivery_state`, `MAX_STORED_MESSAGE_CONTENT_LENGTH + 1` check |
| `tests/test_conversation_service.py` | `9` | Service & Concurrency | Yes | No | **VERIFIED (`9/9` passed)** | Conversation creation from NDR case, transitions, `resolved` immutability, row-locked concurrency, internal note isolation, preview PII redaction, unread counter resets |
| `tests/test_conversation_api.py` | `3` | HTTP Integration / Auth / Tenant Isolation | Yes | No | **VERIFIED (`3/3` passed)** | Auth enforcement across all 10 `/api/conversations*` routes, cross-tenant isolation, note isolation, takeover/release/resolve flows |
| `tests/test_dashboard_summary.py` | `3` | PG Aggregation + HTTP Integration | Yes | No | **VERIFIED (`3/3` passed)** | Tenant-scoped NDR/operation counts, status partition correctness, auth enforcement |
| `tests/test_stage52b_phase2.py` | `15` | Unit (`7`) + PG Integration/Concurrency (`8`) | Yes (`8` DB tests) | No (`FakeDelliveryTMSTransport`) | **VERIFIED (`15/15` passed)** | Contract-aware `4xx` classification across `/reattempt`, `/address`, `/payment-mode`, `/opt-out`, `RecoveryService` guard, durable discovery & `next_retry_at` backoff, bounded auto-reconciliation cap, single-winner `PENDING`/stale concurrency, strict multilingual `STOP` detection, atomic `Tx_STOP`, crash recovery, concurrent/repeated `STOP`, TMS failure immunity, monotonic refresh, cross-shipment suppression, `human_takeover` preservation |
| `tests/test_stage52b_phase3.py` | `11` | PG Integration / Concurrency / Safety | Yes (`11` DB tests) | No (`FakeDelliveryTMSTransport`) | **VERIFIED (`11/11` passed)** | Lease contention & cross-tenant rejection, expiry/reacquisition & stale fencing across all paths, `LeaseHeartbeat` renewal & takeover loss, duplicate/stale/expired confirmations, canonical payload integrity + DB tampering + required `expected_state_version`, pre-/post-`Tx2` takeover, `STOP` preemption + TMS `500` immunity, ambiguous `409 -> awaiting_reconciliation`, deadlock-free mix, pre-/in-/post-dispatch exceptions, abandoned `IN_PROGRESS` & dispatcher exception read-only recovery (`0` blind `POST` replays) |
| `tests/test_stage52b_phase4.py` | `8` | Unit (`4`) + PG Integration / Security (`4`) | Yes (`4` DB tests) | No (mocked Bedrock + `FakeDelliveryTMSTransport`) | **VERIFIED (`8/8` passed)** | Multilingual EN/HI/Hinglish PII scrubbing, false positives & fail-closed residual check, India residency gate, prompt injection & delimiter escaping, invalid JSON/duplicate keys/secret & promise leaks, timeout/throttling fallback, AES-256-GCM AAD/tamper/missing-key/reused-key rejection, unauthorized recovery actions & low-confidence escalation, `STOP` zero-LLM & takeover fencing during extraction, encrypted draft -> `Tx2`/`Tx3` & expiry cleanup |
| `tests/test_stage52b_phase5.py` | `4` | Unit (`1`) + PG / FastAPI Security Integration (`3`) | Yes (`3` DB tests) | No (mocked Bedrock + `FakeDelliveryTMSTransport`) | **VERIFIED (`4/4` passed)** | Message AES-256-GCM encryption/rotation/tamper/AAD/missing key, opaque customer tokens/cross-tenant/IDOR/413/422/residency fallback/dedup/note isolation/revoke/log redaction/login 429/JWT revoke/CORS/headers, takeover 401/STOP 401/confirm replay 409/customer 429, expired token/missing key 503/tampered ciphertext 503/legacy read/concurrent turns |
| `tests/test_stage52b_phase6.py` | `8` | Unit (`1`) + PG / FastAPI Integration (`7`) | Yes (`7` DB tests) | No (mock HTTPX + offline eval mock) | **VERIFIED (`8/8` passed)** | Backfill pagination/dedup/pause/resume/crash/shift/429/5xx, polling concurrency/restart/webhook dedup & 429, recovery kill switch/stale age/fresh checks, reminders `STOP`/takeover/reply/dedup/handoff, abandoned `IN_PROGRESS` reconciliation & exhaustion escalation, legacy message encryption backfill & retention/legal hold, evaluation harness & security-overrides-intent, automation API Ops auth & `no-store` |
| `tests/test_stage52b_phase7.py` | `1` | PG / FastAPI Integration | Yes | No | **VERIFIED (`1/1` passed)** | Integrated auth guards, NDR eligibility filter, strict analytics separation & tenant isolation, recovery summary/cases isolation, honest ops health reporting, `cancel-pending` success + `409` while executing |
| `tests/test_tms_live_sandbox.py` | `1` | Live Sandbox Smoke (`@pytest.mark.live_sandbox`) | No | Yes (`RUN_LIVE_TMS_TESTS=1`) | **SKIPPED (`1/1` skipped by default)** | Reads `/v1/ndr`, checks pincodes, creates isolated `/v1/sandbox/ndr` & schedules reattempt |
| **Total** | **`153`** | — | `90` DB / `62` Non-DB / `1` Live | `1` Optional Live | **`152 passed, 1 skipped`** | Stage 5.2B Phase 7 closure gate full offline backend suite (`72.14s`) |

---

## 4. Frontend Test Inventory (`frontend/__tests__/`)

All **`68` tests across `22` suites** compiled cleanly with `tsconfig.test.json` and passed (`VERIFIED` in Stage 5.2B Phase 5):

| Test File | Test Cases | Domains Verified |
|---|---|---|
| `__tests__/auth.test.tsx` | `9` | Missing `Origin` & `Referer` rejected (`403`), proxy validation, `__Host-` vs dev cookies, `HttpOnly`/`SameSite=Lax`/`Secure`, logout clearing & `immediateRevocation: false`, login UI |
| `__tests__/chat.test.tsx` | `6` | `/chat/[conversationId]` across `en`, `hi`, `hinglish`, `ta`, 7 journeys, disabled offline state & XSS escaping, zero leaked Ops secrets/notes |
| `__tests__/customer-chat-bff.test.ts` | `4` | `/api/customer/*` BFF session cookie (`HttpOnly`, `__Host-` prod), strict `Origin`/`Referer` CSRF rejection, allowlisted confirm fields, zero raw token/Ops/TMS creds leaked |
| `__tests__/conversations-bff.test.ts` | `7` | All 10 `/api/conversations*` BFF routes, cookie JWT forwarding, same-origin POST CSRF checks, error mapping |
| `__tests__/conversations-client.test.ts` | `6` | Same-origin BFF client calls without browser tokens, strict DTO parsing, status/error mapping |
| `__tests__/conversations.test.tsx` | `10` | Inbox loading/unavailable/empty/filtered/paginated/ready states, XSS escaping, note separation, disabled Phase 3 mutation buttons, exact AWB search, Load More |
| `__tests__/dashboard.test.tsx` | `15` | BFF proxy error isolation (`401`, `403`, `429` + `Retry-After`, `500`, `503`, `504`, `502`), strict four-state consistency (no false `0`s), business-friendly labels |
| `__tests__/landing.test.tsx` | `2` | Public landing sections/tagline/links, zero fabricated claims |
| `__tests__/ndr.test.tsx` | `9` | BFF `/api/ndr` & `/api/ndr/[caseId]` auth/validation, `payment_link` browser stripping, exact AWB search, masked detail PII |
| `__tests__/phase7-integration.test.tsx` | `5` | Phase 7 route/module integration, preview mode isolation, zero fake data & honest unavailable states |
| **Total** | **`73`** | **`73 passed, 0 failed, 0 skipped` (`1858.6799ms`, `24` suites)** |

---

## 5. External Live & Build Verifications (`REPORTED` Historical)

External cloud/sandbox checks and Playwright browser builds listed below were reported in prior stages and **not re-executed during this documentation-only audit** (labeled strictly **`REPORTED`**):

| Historical Check | Stage | Reported Output | Repo Scripts / Artifacts | Status |
|---|---|---|---|---|
| **Live Amazon Bedrock Converse Smoke Test** | Stage 5.1 | Invoked `global.amazon.nova-2-lite-v1:0` in `ap-south-1` (`AWS_PROFILE=parcelresq`) returning `"ParcelResQ Bedrock integration successful."` (`request_id=11e7949c-492f-45fc-8f2a-446290ea5230`) | `backend/app/integrations/llm/bedrock_client.py` | **`REPORTED`** |
| **Stage 3.6 Controlled Live TMS Sandbox Write-Back** | Stage 3.6 | Isolated tenant `parcelresq-stage36-verify` verified `reattempt`, `address`, `prepaid`, `opt-out`, `rto` + NDR sync | Artifact `stage36_tms_writeback_plan.md` | **`REPORTED`** |
| **Next.js Typecheck, ESLint & Production Build** | Stage 4B.3B Phase 3 | `npx tsc --noEmit`, `npm run lint`, and `npm run build` (`22/22` routes) passed | `frontend/package.json`, `next.config.ts` | **`REPORTED`** |
| **Real-Backend Live Auth Chrome E2E** | Auth Hardening | Valid login -> `/overview`, invalid rejected, expired denied, logout clears cookie | `frontend/scripts/verify-live-auth-e2e.mjs` + `live_backend_e2e_helper.py` | **`REPORTED`** |
| **Real-Backend Live Conversations Chrome E2E (`8+8` Viewports)** | Stage 4B.3B Phase 3 | `inbox_viewports=8 detail_viewports=8 total=22 messages_loaded=105 cross_tenant_isolated=true` | `frontend/scripts/verify-live-conversations-phase3.mjs` + `live_backend_e2e_helper.py` | **`REPORTED`** |
