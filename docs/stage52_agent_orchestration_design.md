# Stage 5.2 — Agent Orchestration Architecture & Design Blueprint (Execution-Safe Final Revision)

- **Status:** Design Approved — **Stage 5.2B Phases 1–7 Complete** (migration `f2a9c4b7d1e3` unchanged in Phase 7; frontend `73 passed, 0 failed` across `24` suites, `next build` `35/35` routes; backend `151 passed, 1 failed -> fixed test assertion -> 1/1 passed`, `1` live smoke skipped; **Phase 8 not yet started**). Phase 7 fixed `/chat/session-preview` 401 loops via explicit `previewMode` and Strict-Mode-safe single bootstrap guards, added Analytics (`/api/analytics/summary`), honest Operations Health (`/api/operations/health`), Recovery Summary/Cases (`/api/recovery/{summary,cases}`), `cancel-pending`, NDR filters/enrichment, authenticated Next.js BFF proxies (`lib/ops-api-server.ts`), live operator controls on `/conversations/[id]`, and integrated `/recovery`, `/operations`, `/analytics`, and `/settings` UIs.
- **Verified Codebase Models & Services Inspected:**
  - `Shipment` (`backend/app/features/ndr/models.py`): includes `opted_out: Mapped[bool]` (`Boolean`, `NOT NULL`, `default=False`), `tms_key_hash`, `customer_phone_hash`, `delivery_status`, `payment_mode`, `uq_shipments_tenant_awb`, `uq_shipments_tenant_id`.
  - `upsert_ndr_batch()` (`backend/app/features/ndr/repository.py:150-159`): updates `opted_out = shipment_stmt.excluded.opted_out` when `shipments_map` (`ShipmentDetail`) is hydrated.
  - `TmsOperation` & `CustomerOptOut` (`backend/app/features/recovery/models.py:21-139`): durable ledger (`tms_operations`) and suppression ledger (`customer_opt_outs`, `uq_opt_outs_tenant_phone`, **`tms_operation_id UUID NOT NULL`** with composite FK `fk_opt_outs_tenant_operation -> tms_operations.(tms_key_hash, id)`, `ON DELETE RESTRICT`).
  - `OperationStatus` FSM & Repo (`backend/app/features/recovery/state_machine.py`, `repository.py`): `PENDING -> IN_PROGRESS` via `claim_pending_operation()`; stale `IN_PROGRESS` (`>= 120s`, `MIN_STALE_IN_PROGRESS_SECONDS`) or `UNKNOWN_PENDING_RECONCILIATION` `-> RECONCILING` via `claim_for_reconciliation()` with `SELECT ... FOR UPDATE`; `_apply_confirmed_mutation_to_local_records()` syncs `Shipment.opted_out` & `CustomerOptOut` **only** on `OperationStatus.SUCCEEDED`.
  - `RecoveryService` (`backend/app/features/recovery/service.py`): `execute_opt_out()` (`lines 633-668`), `_persist_and_execute()` (`lines 176-237`), `reconcile_operation()` (`lines 670-810`), and `_build_reconciliation_intent_and_replay()` (`lines 851-859` confirm `"opt_out"` `WriteIntent` + `register_opt_out` replay exist today).
  - `DelliveryTMSClient._execute_write()` & `reconcile_write()` (`backend/app/integrations/dellivery_tms/client.py:495-591`): handles `CONFIRMED_SUCCESS`, `CONFIRMED_FAILURE`, and `UNKNOWN_PENDING_RECONCILIATION` (`TMSTransientError`/`TMSRateLimitError` trigger read-only `GET /v1/shipments/{awb}` check before returning).
  - `ConversationService` (`backend/app/features/conversations/service.py`): `append_message()` blocks `assistant` messages when `human_takeover=True` (`lines 463-466`); `take_over_conversation()` (`for_update=True`) transfers control to human operator.

---

## 1. Decision Register & Unresolved Assumptions

| Area | Approved Decision / Rule | Status | Code Evidence / Proposed Addition |
|---|---|---|---|
| **LLM vs. Deterministic Split** | Nova 2 Lite extracts structured intent only; deterministic Python rules authorize actions; `RecoveryService` executes all TMS mutations | **Retained** | Existing `recovery/rules.py` + `RecoveryService` |
| **Pending Address Draft Storage** | Short-lived **AES-256-GCM encrypted PostgreSQL persistence** (`ADDRESS_DRAFT_ENCRYPTION_KEY`) with expiry and AAD binding | **Approved** | Proposed additive `conversations.pending_address_draft_ciphertext` + `pending_action_expires_at` |
| **Bedrock Data Residency** | **Fail closed by default** (`bedrock_require_regional_residency = True`) | **Approved** | `apac.*` NOT assumed India-only; global routing requires explicit documented exception |
| **Customer Token Lifecycle** | Cryptographically random bearer exchanged via **BFF `HttpOnly` cookie**, stored as **SHA-256 hash**, **`<= 72h` max TTL** | **Approved** | Reuses existing `customer_token_hash` & `customer_token_expires_at`; immediate revocation on `resolved` / `STOP` |
| **Concurrency, Fencing & Lease Loss** | Short DB transactions + heartbeat-renewed lease + monotonic **`lease_generation` fencing token** + distinct rules for pre- vs. post-dispatch lease loss | **Mandatory Revision (C1)** | Zero DB locks during Bedrock/TMS; once dispatched, never assumes cancellation or blindly duplicates writes |
| **Atomic Execution Claim** | Mandatory atomic `awaiting_confirmation -> executing` claim verifying 8 preconditions prior to dispatch | **Mandatory Revision (C2)** | Clean arbitration against `/takeover` without false cancellation notices |
| **Crash-Safe `STOP` Dispatch & Existing Schema Reuse** | Persist `TmsOperation(PENDING)` + `CustomerOptOut` + `Shipment.opted_out = True` + conversation closure **locally BEFORE external TMS dispatch** | **Mandatory Revision (C2)** | Reuses existing `tms_operations`, `customer_opt_outs` (`tms_operation_id` FK), `shipments.opted_out`; proposes background dispatcher for unfinished ops |
| **PII Scrubbing Before Bedrock** | Fail-closed multilingual scrubber across **entire prompt + history**; **zero customer pincodes or landmarks sent to Bedrock** | **Retained** | Unicode digit normalization, metadata matching, local extraction; escalate on uncertainty |
| **Message Delivery Semantics** | Distinct `persisted` / `accepted` / `delivered` / `read` (plus `received` / `failed`) | **Retained** | Proposed `CHECK` constraint expansion on `conversation_messages.delivery_state`; simulator stops at `accepted` |

### Unresolved Assumptions & Proposed Schema Changes
- **Unresolved Assumptions:**
  1. **India-Resident Bedrock Target (`UNRESOLVED`):** Need read-only AWS Bedrock verification (`aws bedrock list-inference-profiles --region ap-south-1`) confirming whether an India-resident Nova 2 Lite profile exists; until verified or explicitly exempted, `bedrock_require_regional_residency = True` fails closed.
  2. **Secrets Provisioning (`UNRESOLVED`):** Cloud/local runtime must supply a dedicated 256-bit `ADDRESS_DRAFT_ENCRYPTION_KEY` separate from `OPERATOR_AUTH_SECRET`.
- **Summary of Proposed Additive Schema Changes (Stage 5.2B Migration Only — None Exist Yet):**
  1. `conversations` additions: `processing_lease_id` (`UUID`), `lease_generation` (`BigInteger default 0`), `processing_lease_expires_at` (`DateTime(tz)`), `state_version` (`BigInteger default 0`), `workflow_stage` (`String(40) CHECK`), `pending_action_version` (`Integer default 0`), `pending_action_type` (`String(32)`), `pending_action_fingerprint` (`String(64)`), `pending_action_payload` (`JSONB` non-PII slots), `pending_address_draft_ciphertext` (`Text`), `pending_action_expires_at` (`DateTime(tz)`), `clarification_count` (`Integer CHECK >= 0`), `handoff_reason` (`String(120)`), `reminder_count` (`Integer CHECK 0..1`), `reminder_due_at`, `next_reminder_at`, `reminder_sent_at`, `active_tms_operation_id` (`UUID` nullable composite FK -> `tms_operations`).
  2. `tms_operations` addition (proposed if fine-grained pre-wire crash visibility is desired beyond `started_at` + `IN_PROGRESS` reconciliation): `dispatched_at` (`DateTime(tz)` nullable) + `next_retry_at` (`DateTime(tz)` nullable) + index `ix_tms_operations_pending_dispatch` on `(status, operation_type, created_at)` for durable recovery discovery.
  3. `conversation_messages` constraint update: expand `ck_conv_messages_delivery_state` from `('received', 'sending', 'sent', 'failed')` to include `('received', 'persisted', 'accepted', 'delivered', 'read', 'failed')`.
  4. `ndr/repository.py` upsert adjustment (future code change): preserve monotonic `opted_out = Shipment.opted_out | excluded.opted_out` so TMS sync lag never unsets a local `STOP`.

---

## 2. Explicit Distinction Between External TMS Outcomes

Every external TMS action routed through `RecoveryService` settles into one of three non-overlapping outcome classes (`OperationOutcomeState` / `OperationStatus`), mapped directly to customer and operator messaging:

| Outcome Class | Ledger Status (`OperationStatus`) | Verified Code Meaning | Allowed Customer / Operator Representation |
|---|---|---|---|
| **Confirmed Success** | `SUCCEEDED` | Verified successful mutation matching the endpoint contract (HTTP `2xx` with valid HTTPS `<=255` `payment_link` if prepaid) OR `reconcile_operation()` matched state/timeline via `GET /v1/shipments/{awb}`. | **Only state allowed** to confirm rescue/update (`"Reattempt scheduled for ..."`, valid `payment_link`, `"Address updated"`, `"RTO confirmed"`). |
| **Confirmed Failure** | `FAILED` | Endpoint-specific response contract (status **and** documented error code/body semantics) **explicitly establishes rejection without mutation** (e.g., verified validation rejection before write, `401`/`403` auth failure prior to execution, or contract-confirmed `404`). **Blanket HTTP `4xx` status codes MUST NOT be treated as confirmed failure.** | Never claim rescue or cancellation success. Escalate to human handoff with `last_error_code` (or request valid alternative if safe). |
| **Unknown Outcome** | `IN_PROGRESS` *(worker crashed mid-flight)* or `UNKNOWN_PENDING_RECONCILIATION` *(ambiguous `4xx`/`409`, unrecognized error body, retries exhausted, lost response, or `INVALID_PAYMENT_LINK`)* | Response semantics **cannot establish whether the external mutation occurred** — e.g., HTTP `409` idempotency conflict or already-processed state, undocumented `4xx` payload, timeout, `5xx` exhaustion, or crash mid-flight. Truth is unknown until `GET /v1/shipments/{awb}` confirms or disproves it. | **Never claim success AND never claim the request was cancelled.** Transition conversation to `workflow_stage="awaiting_reconciliation"` / human operator attention until `reconcile_operation()` resolves it. |

> **Current Code Enforcement Gap (Required Fix in Stage 5.2B Phase 2):** In the **current** codebase, `DelliveryTMSClient._request_with_retries()` (`backend/app/integrations/dellivery_tms/client.py:243-260`) raises `TMSAuthenticationError` (`401`/`403`), `TMSNotFoundError` (`404`), and `TMSValidationError` (`400`/`409`/`422`), and `_execute_write()` (`client.py:541-549`) maps **all three exception classes wholesale to `OperationOutcomeState.CONFIRMED_FAILURE`**. During Stage 5.2B Phase 2, **both `DelliveryTMSClient` and `RecoveryService`** must enforce endpoint-specific, error-code-aware classification: only responses verified to have rejected without mutation map to `CONFIRMED_FAILURE`/`FAILED`; ambiguous `409` (e.g., idempotency/already-processed conflicts) and unrecognized `4xx` payloads must trigger `reconcile_write()` / settle as `UNKNOWN_PENDING_RECONCILIATION`, never `FAILED`.

---

## 3. Lease Loss & Dispatch-Boundary Safety (`Correction 1`)

### Lease Renewal, Fencing Token (`lease_generation`) & Durable Idempotency
- **Acquire (`Tx1`):** `UPDATE conversations SET processing_lease_id = :lease_id, lease_generation = lease_generation + 1, processing_lease_expires_at = now() + interval '45 seconds' WHERE tms_key_hash = :tenant AND id = :conv_id AND (processing_lease_id IS NULL OR processing_lease_expires_at < now()) RETURNING lease_generation, state_version`. Immediately **commit `Tx1`** (no open locks during Bedrock/TMS calls).
- **Heartbeat Renewal (`every 15s` inside external I/O):** Standalone micro-transaction executing `UPDATE conversations SET processing_lease_expires_at = now() + interval '45 seconds' WHERE tms_key_hash = :tenant AND id = :conv_id AND processing_lease_id = :lease_id AND lease_generation = :expected_gen`. A `0`-row update proves lease theft -> worker aborts immediately if pre-dispatch.
- **Crash Recovery & Independent Idempotency:** Crashed workers stop renewing (`<= 45s` expiry), allowing replacement workers to acquire `lease_generation + 1`. Even across lease handoffs, **`conversation_messages` (`uq_conv_messages_tenant_conv_idempotency`) and `tms_operations` (`uq_tms_operations_tenant_idempotency`) provide durable idempotency independent of the lease**.

### Exact Semantics Across the Four Lease-Loss & Crash Boundaries

| Scenario | Moment of Failure | Mandatory Rule & Safe Handling |
|---|---|---|
| **Case 1: Lease Loss BEFORE External TMS Dispatch** | Heartbeat fails during Bedrock/pincode pre-check, OR operator takeover / replacement worker commits before `Tx2` Execution Claim | `Tx2` (`awaiting_confirmation -> executing`) checks `(processing_lease_id, lease_generation, state_version, !human_takeover, !opted_out, expiry)`. Fails with `0` rows updated. **Zero `TmsOperation` write, zero decryption, zero HTTP POST to TMS.** |
| **Case 2: Lease Loss AFTER External TMS Request Dispatched** | `Tx2` succeeded, `TmsOperation` (`PENDING -> IN_PROGRESS`) is persisted, and `httpx` POST was sent; conversation lease expires or operator takes over concurrently while response arrives | **Losing the conversation lease NEVER cancels the HTTP POST on Dellivery TMS.** Worker still completes `RecoveryService._persist_tms_outcome()` on `tms_operations` cleanly (locked by `tms_operations.id`, independent of conversation lease). When attempting `Tx3` (`conversations` update), `lease_generation` check returns `0` rows -> stale worker **does NOT overwrite `conversations` or emit an assistant reply**, avoiding false cancellation claims or double messages. Replacement/operator reconciles outcome from persisted `TmsOperation`. |
| **Case 3: Lease Loss WHILE Waiting for TMS Response (`5xx` Retry / Socket Wait)** | Worker is suspended inside `DelliveryTMSClient._execute_write()` retry/backoff after Attempt #1 hit the wire; lease expires and replacement worker claims `lease_generation + 1` | Once Attempt #1 hit the wire, **treat the mutation as potentially executed externally**. Replacement worker seeing `workflow_stage="executing"` or `active_tms_operation_id` (`status='IN_PROGRESS' | 'UNKNOWN_PENDING_RECONCILIATION'`) **MUST NOT generate a new idempotency key or issue a fresh mutation**; it either waits or routes through `RecoveryService.reconcile_operation()` (`GET /v1/shipments/{awb}` check first!). Note architectural gap: `DelliveryTMSClient._execute_write()` retry loop itself has no cancellation hook per `lease_generation`, which is safe because `idempotency_key` stays identical and stale worker is fenced from mutating `conversations` in `Tx3`. |
| **Case 4: Worker Crash AFTER TMS Execution Before Local Finalization** | TMS returned `200 OK` (or committed before socket drop), and Python process dies before `finalize_operation()` commits `SUCCEEDED` | `tms_operations` remains `status='IN_PROGRESS'` (same crash mode already handled by `test_application_restart_reconciles_crashed_in_progress_operation` in `recovery`). Existing `claim_for_reconciliation()` recovers stale `IN_PROGRESS` rows once **`>= 120s`** (`MIN_STALE_IN_PROGRESS_SECONDS`) elapses, checks `GET /v1/shipments/{awb}`, and reconciles cleanly. **Future Stage Requirement:** No background reconciliation worker exists yet today (`reconcile_operation` is manual via API); Stage 5.2B/5.3 background sweeper will invoke `RecoveryService.reconcile_operation()` periodically using `reconcile_operation(..., retry_if_absent=...)`. Never report rescue success until `OperationStatus.SUCCEEDED`. |

### Race Diagram: Pre-Dispatch vs. Post-Dispatch Lease Loss & Worker Crash Recovery

```mermaid
sequenceDiagram
    participant W1 as "Worker 1 (gen=1)"
    participant DB as "PostgreSQL (conversations + tms_operations)"
    participant W2 as "Worker 2 / Takeover (gen=2)"
    participant TMS as "Dellivery TMS (/v1/shipments/*)"

    W1->>DB: "Tx1: Acquire lease (gen=1) -> COMMIT"
    alt "Scenario A: Lease Lost BEFORE Dispatch"
        W2->>DB: "Steal expired lease (gen=2) or Operator /takeover -> COMMIT"
        W1->>DB: "Tx2: Claim awaiting_confirmation -> executing (WHERE lease_gen=1)"
        DB-->>W1: "0 rows matched -> Abort Immediately (ZERO TMS Call)"
    else "Scenario B: Lease Lost AFTER Dispatch / While Waiting"
        W1->>DB: "Tx2: Claim executing + create TmsOperation (PENDING->IN_PROGRESS, key=K) -> COMMIT"
        W1->>TMS: "HTTP POST with Idempotency-Key=K (In-Flight on Wire)"
        W2->>DB: "Lease expires (45s) -> W2 bumps gen=2 OR Operator /takeover"
        Note over W2,DB: "W2 sees workflow_stage='executing' + active_tms_operation_id -> NEVER issues 2nd mutation"
        W2->>DB: "Persist honest note: mutation in flight / reconciliation required (never claim cancelled)"
        TMS-->>W1: "Delayed 200 OK or Timeout"
        W1->>DB: "Finalize TmsOperation safely by op.id (SUCCEEDED or UNKNOWN_PENDING_RECONCILIATION)"
        W1->>DB: "Tx3: Update conversations (WHERE lease_gen=1)"
        DB-->>W1: "0 rows matched -> Stale Worker 1 drops automated reply (no overwrite of W2 state)"
    else "Scenario C: Crash AFTER TMS Execution Before Local Finalization"
        W1-xW1: "Process Crashes While TmsOperation=IN_PROGRESS"
        Note over W2,TMS: "After >=120s MIN_STALE_IN_PROGRESS_SECONDS, future Reconciliation Worker runs reconcile_operation()"
        W2->>DB: "claim_for_reconciliation() -> IN_PROGRESS -> RECONCILING -> COMMIT"
        W2->>TMS: "GET /v1/shipments/{awb} (inspect timeline/state before any replay)"
        TMS-->>W2: "Timeline matches -> Promote SUCCEEDED (never duplicate write)"
    end
```

---

## 4. Crash-Safe `STOP` Dispatch & Existing Ledger Verification (`Correction 2`)

### Evidence-Based Findings on Existing `TmsOperation` / `RecoveryService`
Inspecting `recovery/{models,repository,service,state_machine}.py` confirms:
- **Re-usable Today:**
  - `TmsOperation` (`tms_operations`) stores `id`, `tms_key_hash`, `shipment_id`, `awb`, `ndr_case_id`, `operation_type="opt_out"`, `status`, `idempotency_key` (`uq_tms_operations_tenant_idempotency`), `request_fingerprint`, `attempt_count`, `started_at`, `completed_at`, `reconciled_at`, `reconciliation_outcome`.
  - `claim_pending_operation()` (`repository.py:203-218`) executes an **atomic `UPDATE ... WHERE status='PENDING' RETURNING *`** so two competing workers claiming the same `PENDING` operation cannot both acquire dispatch!
  - `reconcile_operation()` (`service.py:670-810`) + `claim_for_reconciliation()` (`repository.py:224-267`) handles `"opt_out"` (`WriteIntent(operation_type="opt_out")`, matching `shipment.opted_out` or `"CUSTOMER_OPTED_OUT"`, and replaying `register_opt_out` with the original `idempotency_key` if absent).
  - `CustomerOptOut` (`customer_opt_outs`) already enforces tenant-wide suppression by `(tms_key_hash, customer_phone_hash)` with `tms_operation_id NOT NULL` FK pointing to `tms_operations`.
- **Verified Existing Gaps / Limitations Requiring Design Attention:**
  1. `RecoveryService.execute_opt_out()` does **not** persist `CustomerOptOut` or `Shipment.opted_out` until `OperationStatus.SUCCEEDED`.
  2. There is **no background discovery/dispatcher worker** querying unfinished `PENDING`, stale `IN_PROGRESS`, or `UNKNOWN_PENDING_RECONCILIATION` opt-out operations (`list_operations()` only supports paginated UI reads).
  3. `TmsOperation` lacks a dedicated `dispatched_at` / `next_retry_at` column; therefore **any** crashed `IN_PROGRESS` row is treated conservatively as potentially dispatched after `120s` and reconciled via `GET /v1/shipments/{awb}` first before replaying.
  4. `OperationStatus.FAILED` (`4xx` rejection) is terminal (`ALLOWED_OPERATION_TRANSITIONS[FAILED] == frozenset()`). Local suppression (`CustomerOptOut` + `Shipment.opted_out`) **must** remain intact even if TMS returns `4xx`/`FAILED`; future retry of TMS `/opt-out` after manual fix creates a new `TmsOperation` row while `CustomerOptOut` keeps its `ON DELETE RESTRICT` reference to the original ledger row.

### Durable Local-First `STOP` Commit & Crash-Safe Dispatch Contract

```mermaid
sequenceDiagram
    participant C as "Customer Turn (STOP)"
    participant DB as "PostgreSQL (Existing Ledger + OptOut)"
    participant W1 as "Dispatcher / Recovery Worker 1"
    participant W2 as "Competing Worker 2"
    participant TMS as "Dellivery TMS (/opt-out & /shipments)"

    Note over C,DB: "Step 1: Tx_STOP Commits Local Suppression BEFORE Any External HTTP Call"
    C->>DB: "Tx_STOP: create_or_get_operation(type='opt_out', status='PENDING') -> op.id"
    C->>DB: "Tx_STOP: INSERT CustomerOptOut(tms_operation_id=op.id) ON CONFLICT DO NOTHING + SET Shipment.opted_out=True"
    C->>DB: "Tx_STOP: Resolve Conv (workflow_stage='closed_opt_out', revoke customer_token_hash, wipe draft, release lease)"
    DB-->>C: "COMMIT Tx_STOP (Permanent Local Suppression Now Guaranteed)"

    Note over W1,TMS: "Step 2: Durable Discovery & Single-Winner Dispatch Claim"
    par "Worker 1 & Worker 2 Discover Unfinished PENDING Opt-Out Op"
        W1->>DB: "claim_pending_operation(op.id) -> UPDATE WHERE status='PENDING' -> IN_PROGRESS"
        DB-->>W1: "Returns claimed row (Winner)"
    and "Concurrent Worker 2"
        W2->>DB: "claim_pending_operation(op.id) -> UPDATE WHERE status='PENDING'"
        DB-->>W2: "Returns None (Blocked cleanly -> Exits)"
    end

    alt "Crash Case 1: Crash AFTER Tx_STOP BEFORE Dispatch (status='PENDING')"
        Note over W1,DB: "Process restarts; Discovery Worker selects unfinished PENDING opt_out rows -> claim_pending_operation() succeeds -> dispatches /opt-out with op.idempotency_key"
    else "Crash Case 2: Crash AFTER HTTP Dispatch BEFORE Response (status='IN_PROGRESS')"
        W1->>TMS: "POST /v1/shipments/{awb}/opt-out (Idempotency-Key=op.idempotency_key)"
        W1-xW1: "Process Crashes"
        Note over W2,TMS: "After >=120s stale window, Recovery Worker runs claim_for_reconciliation() -> GET /v1/shipments/{awb}"
        W2->>TMS: "GET /v1/shipments/{awb}"
        alt "TMS opted_out=True"
            W2->>DB: "finalize_operation(SUCCEEDED)"
        else "TMS opted_out=False"
            W2->>DB: "transition_reconciling_to_in_progress() -> Replay POST /opt-out with SAME idempotency_key"
        end
    else "TMS Returns 5xx/Timeout or Permanent 4xx"
        Note over DB: "TmsOperation settles as UNKNOWN_PENDING_RECONCILIATION or FAILED; CustomerOptOut + Shipment.opted_out REMAIN TRUE locally!"
    end
```

1. **Discovery (`list_pending_and_reconcilable_opt_outs` — Proposed Future Method):** Background sweeper queries `(status == 'PENDING')` immediately (oldest first, ordered by `created_at`) OR `(status == 'IN_PROGRESS' AND started_at <= now() - 120s)` OR `(status == 'UNKNOWN_PENDING_RECONCILIATION' AND updated_at <= next_retry_at)`.
2. **Single-Winner Claim:** For `PENDING`, `claim_pending_operation()` atomically transitions `PENDING -> IN_PROGRESS`; for `IN_PROGRESS`/`UNKNOWN_PENDING_RECONCILIATION`, `claim_for_reconciliation()` locks `FOR UPDATE` and transitions `-> RECONCILING`, ensuring **at most one worker dispatches or reconciles the operation at any time**.
3. **Dispatch State & Idempotency:** Adding proposed optional `dispatched_at` on `tms_operations` explicitly marks whether HTTP wire dispatch began; regardless, `op.idempotency_key` (`prq-opt_out-<sha256[:24]>`) is stored at `Tx_STOP` creation time and reused across all retries and `transition_reconciling_to_in_progress()` replays.
4. **Permanent Local Suppression:** Because `Tx_STOP` writes `CustomerOptOut`, `Shipment.opted_out = True`, revoked token, wiped draft, and `closed_opt_out` **before TMS contact**, and future `upsert_ndr_batch` preserves `Shipment.opted_out | excluded.opted_out`, customer outreach remains permanently blocked across all shipments for that phone hash even if Dellivery TMS is completely unreachable.

---

## 5. End-to-End Orchestration Pipeline Summary *(Components 1–8 Retained)*

- **Component 1 (Intake):** Cookie-authenticated session (`<= 72h`, fragment/POST exchange), `1..2000` length check, short `Tx1` (`idempotency_key` + `processing_lease_id` + `lease_generation+1`), immediate `Tx_STOP` fast-path on `STOP`.
- **Component 2 (PII Layer):** Unicode digit norm, local pincode/landmark/street extraction (**never passes pincodes/landmarks to Bedrock**), **scans entire prompt + history**, persists scrubbed `conversation_messages.content`, fails closed on uncertainty to Component 8.
- **Component 3 (`BedrockLLMClient.converse_structured`):** Enforces `bedrock_require_regional_residency = True`; strict `ExtractedTurnIntent` schema + pre-computed 4-day IST table.
- **Component 4 (State Manager):** Tracks `state_version`, `lease_generation`, encrypted AES-256-GCM pending address draft (`ADDRESS_DRAFT_ENCRYPTION_KEY`, wiped on settle), durable `reminder_count <= 1`.
- **Component 5 (Policy Engine):** Re-validates IST dates, live pincode, COD eligibility, anti-promise, and opt-out at proposal time **and** immediately before `Tx2` execution claim.
- **Component 6 (Executor):** Executes **only** post-`Tx2` (`awaiting_confirmation -> executing`); delegates through `RecoveryService` with same-key idempotency and outcome reconciliation.
- **Component 7 (Responder):** Enforces `persisted` / `accepted` (simulator cap) vs. `delivered` / `read` (external webhook only); never claims rescue unless `OperationStatus.SUCCEEDED`.
- **Component 8 (Handoff & Durable Reminders):** Transfers control cleanly via `ConversationService`, writes isolated `conversation_notes`, never claims TMS cancellation when racing post-`executing` claim, and handles single-reminder non-reply timeouts cleanly via atomic DB claims.

---

## 6. Complete Design-Level Test Requirements Matrix *(28 Scenarios Total)*

### Core Prerequisite, Security & Concurrency Tests (`1–20`)
1. Encrypted pending-address recovery across server restart + wipe after `SUCCEEDED`/cancel/opt-out/expiry.
2. Missing/invalid `ADDRESS_DRAFT_ENCRYPTION_KEY` fails closed to operator handoff without plaintext `JSONB` fallback.
3. Historical multi-turn PII leakage check across **full serialized prompt + history**; fail-closed bypass on residual PII.
4. Multilingual PII edge cases (Devanagari/Tamil/fullwidth numerals, spaced phones, regional address terms, no pincodes/landmarks forwarded to Bedrock).
5. Rapid concurrent customer messages (`processing_lease_id` lock-free rejection without duplicate Bedrock/TMS work).
6. Stale pending confirmation (`pending_action_expires_at`, midnight IST rollover, or `version`/`fingerprint` mismatch) blocks execution cleanly.
7. Pending confirmation bound to `pending_action_version` + revalidated against live shipment state before execution.
8. Duplicate TMS action replay deduplicated by `idempotency_key` (`1` external TMS request).
9. `UNKNOWN_PENDING_RECONCILIATION` & `INVALID_PAYMENT_LINK`: never claims success; sets reconciliation attention state without claiming unbuilt auto-scheduler.
10. Customer token (`<= 72h`) expiry, immediate revocation on `resolved` / `STOP`, zero reusable token in URLs/Referers/logs.
11. Cross-tenant customer-token isolation (`404`/`403`; headers cannot override tenant scope).
12. Delivery-state accuracy (`persisted` in DB -> `accepted` on simulator return; never `delivered`/`read` without channel webhook proof).
13. Lease expiry during Worker A processing (`45s` TTL) increments `lease_generation` on Worker B; stale Worker A fenced on DB commit.
14. Lease heartbeat renewal succeeds only when `(lease_id, lease_generation)` matches; stolen-lease `0`-row renewal aborts immediately.
15. Operator takeover race BEFORE `Tx2` Execution Claim aborts cleanly with `0` TMS calls.
16. Operator takeover race AFTER `Tx2` Execution Claim (`workflow_stage="executing"`) suppresses automated follow-up while recording true TMS state cleanly (no false cancellation claim).
17. Concurrent `STOP` vs. pending TMS confirmation preserves mutual exclusion cleanly via `state_version` & Execution Claim preconditions.
18. Background durable reminder atomic claim (`reminder_count` `CHECK <= 1`, no in-memory timer).
19. Bedrock residency policy fails closed when `bedrock_require_regional_residency=True` and global/unverified cross-region model ID is set.
20. `ConversationNote` strictly isolated from customer chat endpoints & `CustomerConversationView`.

### Mandatory Execution-Safety & Crash-Safe `STOP` Tests (`Correction 3: #21–28`)
21. **Lease lost before TMS dispatch:** Worker loses lease during pre-dispatch Bedrock/pincode check or before `Tx2` claim → verify **`0` `TmsOperation` rows claimed and `0` HTTP calls to mocked TMS**.
22. **Lease lost after TMS dispatch:** `Tx2` commits `executing` and `POST` hits mocked TMS; concurrent lease theft or takeover occurs before HTTP finishes → verify worker finishes `TmsOperation` persistence, does **NOT** mark `OperationStatus.CANCELLED` or falsely claim cancellation in customer messages/notes, and loses `Tx3` conversation write cleanly via fencing token.
23. **Worker crashes after TMS dispatch and before local finalization:** Simulate worker exception/crash immediately after mocked TMS commits `200 OK` (`TmsOperation` stranded in `IN_PROGRESS`) → verify after `>= 120s` stale gate `reconcile_operation()` fetches `GET /v1/shipments/{awb}`, confirms match, promotes `SUCCEEDED`, and sends **zero** duplicate `POST` mutations.
24. **Replacement worker does not duplicate uncertain mutation:** After Worker 1 leaves `workflow_stage="executing"` / `active_tms_operation_id` in `IN_PROGRESS` or `UNKNOWN_PENDING_RECONCILIATION`, replacement worker processes a retry/follow-up turn and **must invoke reconciliation using the persisted `idempotency_key` (`0` new second mutation keys generated)**.
25. **Crash after `Tx_STOP` commits but before TMS dispatch:** Commit `Tx_STOP` (`TmsOperation(status="PENDING")`, `CustomerOptOut`, `Shipment.opted_out=True`, token revoked) and crash before `POST /opt-out` → verify local opt-out suppression already blocks new messages/reattempts immediately while TMS ledger remains `PENDING`.
26. **Restart recovers pending `STOP` operation:** Run unfinished `opt_out` recovery sweeper after crash in #25 → verify `claim_pending_operation()` transitions `PENDING -> IN_PROGRESS`, executes `POST /v1/shipments/{awb}/opt-out` with original `op.idempotency_key`, and settles `SUCCEEDED`.
27. **Two recovery workers compete for the same `STOP` operation:** Spawn two concurrent dispatch workers targeting the same `PENDING` (and another pair targeting stale `>= 120s` `IN_PROGRESS`) `opt_out` `TmsOperation` → verify `claim_pending_operation()` / `claim_for_reconciliation()` `FOR UPDATE` guarantees **strictly 1 worker calls external TMS** (`httpx` call count == `1`).
28. **`STOP` remains locally enforced when external dispatch repeatedly fails:** Mock TMS returning `500`s and `422`s on `/opt-out` + run `upsert_ndr_batch` webhook hydration returning `opted_out=False` → verify `CustomerOptOut` + `Shipment.opted_out` (with monotonic upsert fix) keep blocking recovery attempts across both the triggering AWB and another AWB sharing `customer_phone_hash`, using existing schema tables without duplicate opt-out state.
29. **Contract-aware HTTP `4xx` classification in `DelliveryTMSClient` & `RecoveryService`:** Mock endpoint responses returning (a) `409` idempotency/already-processed conflict, (b) unrecognized/undocumented `4xx` JSON body, and (c) documented pre-mutation validation rejection (`400`/`422`) → verify `(a)` and `(b)` route through `reconcile_write()` and settle as `SUCCEEDED` (if state matches) or `UNKNOWN_PENDING_RECONCILIATION` (never blanket `FAILED`), while only `(c)` becomes `CONFIRMED_FAILURE`/`FAILED`.

---

## 7. Approved Phased Implementation Sequence *(Stage 5.2B — Not Yet Started)*

Each phase requires its own automated tests and explicit review before proceeding to the next. Bedrock-driven recovery actions **must not** be implemented before deterministic execution and suppression boundaries are verified reliable:

1. **Phase 1 — Schema Migration & State-Machine Foundations:** Additive Alembic migration (`conversations` lease/fencing/workflow/encrypted-draft/reminder columns, optional `tms_operations.{dispatched_at,next_retry_at}` + dispatch index, `conversation_messages.delivery_state` constraint expansion) and monotonic `Shipment.opted_out` preservation in `upsert_ndr_batch()`.
2. **Phase 2 — Durable Operation Dispatch, `4xx` Classification & `STOP` Suppression:** Contract-aware `4xx` classification in `DelliveryTMSClient` and `RecoveryService`, local-first atomic `Tx_STOP` reusing `TmsOperation`/`CustomerOptOut`/`Shipment.opted_out`, and durable unfinished-operation discovery/single-winner dispatch.
3. **Phase 3 — Lease Fencing & Atomic Execution Claims:** `45s` lease acquisition, `15s` fenced heartbeat renewal (`lease_generation`), `state_version` guards, and mandatory `awaiting_confirmation -> executing` `Tx2` claim racing safely with operator `/takeover`.
4. **Phase 4 — PII Scrubbing & Bedrock Orchestration:** AES-256-GCM encrypted pending-address draft handling (`ADDRESS_DRAFT_ENCRYPTION_KEY`), fail-closed multilingual PII scrubber (no pincodes/landmarks to Bedrock, full-history scan), `bedrock_require_regional_residency=True`, and `BedrockLLMClient.converse_structured()`.
5. **Phase 5 — Customer Token Lifecycle & Messaging:** `<= 72h` SHA-256 customer token exchange via BFF `HttpOnly` cookie, immediate revocation on `resolved`/`STOP`, rate limiting, `persisted`/`accepted` simulator semantics, and live `/chat/[conversationId]` integration.
6. **Phase 6 — Reminders, Reconciliation & End-to-End Evaluation:** Durable atomic `reminder_count <= 1` worker, background reconciliation sweeper, `/api/eval/conversations*` hooks, and 300-case `sample_conversations.jsonl` evaluation harness.
