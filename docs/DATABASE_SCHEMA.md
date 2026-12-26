# ParcelResQ — Database Schema & Persistence Design

This document describes the **actual implemented PostgreSQL 17 schema**, SQLAlchemy 2.0 ORM models, composite tenant constraints, and Alembic migration chain in `ParcelResQ`. No planned tables (such as agent run logs or evaluation runs) are included as existing schema.

Cross-references: [ARCHITECTURE.md](ARCHITECTURE.md) (ER & component context) | [SECURITY_AUDIT.md](SECURITY_AUDIT.md) (composite tenant FK verification).

---

## 1. Engine, Conventions & Migration History

- **Database Engine:** PostgreSQL `17-alpine` (`docker-compose.yml`, container `parcelresq-postgres`, database `parcelresq`, user `parcelresq`, persistent volume `postgres_data`; isolated offline test DB `parcelresq_test`).
- **Driver & ORM:** `SQLAlchemy==2.1.10` (`sqlalchemy[asyncio]`) with `asyncpg==0.32.0`, `greenlet==3.5.6`, shared declarative base `app.core.database.Base`.
- **Type & Naming Conventions:**
  - Primary keys use native PostgreSQL `UUID(as_uuid=True)`.
  - Timestamps use timezone-aware `DateTime(timezone=True)` defaulting to `func.now()`.
  - Enumerated values use constrained `String(...)` columns (and explicit PostgreSQL `CHECK` constraints on conversation tables) rather than native PostgreSQL `ENUM` types.
  - Every table stores `tms_key_hash` (`String(64)` — SHA-256 hex digest of the tenant's Dellivery TMS API key) and participates in **composite tenant foreign keys** `(tms_key_hash, parent_id)`.
- **Alembic Environment (`backend/alembic/env.py`):** Imports `app.features.conversations.models`, `app.features.ndr.models`, and `app.features.recovery.models` into `Base.metadata`.
- **Migration Chain (Head: `f2a9c4b7d1e3`):**

| Revision | Parent | Migration File | Purpose |
|---|---|---|---|
| `70f35ecb1a32` | *(base)* | `backend/alembic/versions/70f35ecb1a32_create_shipments_and_ndr_cases.py` | Creates `shipments` and `ndr_cases` |
| `978893e6d221` | `70f35ecb1a32` | `backend/alembic/versions/978893e6d221_create_tms_operations_and_opt_outs.py` | Creates `tms_operations` and `customer_opt_outs` |
| `6ec6fb055bb9` | `978893e6d221` | `backend/alembic/versions/6ec6fb055bb9_enforce_composite_tenant_foreign_keys.py` | Runs preflight checks and upgrades all FKs to composite `(tms_key_hash, ...)` tenant FKs (reversible `downgrade()`) |
| `112a6e7052ab` | `6ec6fb055bb9` | `backend/alembic/versions/112a6e7052ab_create_conversation_persistence_tables.py` | Creates `conversations`, `conversation_messages`, and `conversation_notes` |
| `29bc7a35d542` | `112a6e7052ab` | `backend/alembic/versions/29bc7a35d542_add_orchestration_schema_foundations.py` | Stage 5.2B Phase 1: adds 18 orchestration/lease/draft/reminder/op-link columns + composite FK + CHECKs + partial indexes to `conversations`; adds `tms_operations.next_retry_at` + `ix_tms_operations_pending_dispatch`; expands `ck_conv_messages_delivery_state` backward-compatibly |
| `c8d1f4e2a9b7` | `29bc7a35d542` | `backend/alembic/versions/c8d1f4e2a9b7_expand_message_content_for_encryption.py` | Stage 5.2B Phase 5: expands `ck_conv_messages_content_length` from `1..2000` to `1..12288` to store AES-256-GCM base64url envelopes (`msgenc:v1:...`) for up to 2,000 multibyte UTF-8 characters (plaintext cap remains `2000`); refuses downgrade if any row exceeds `2000` chars |
| `f2a9c4b7d1e3` *(HEAD)* | `c8d1f4e2a9b7` | `backend/alembic/versions/f2a9c4b7d1e3_add_phase6_automation_tables.py` | Stage 5.2B Phase 6: adds `conversations.legal_hold` (`default false`) and 6 durable automation tables (`ndr_backfill_jobs`, `ndr_ingestion_state`, `recovery_activation_decisions`, `conversation_reminder_attempts`, `automation_controls`, `automation_job_runs`) with composite tenant FKs and partial unique safety indexes |

---

## 2. Entity-Relationship Diagram

```mermaid
erDiagram
    shipments ||--o{ ndr_cases : "composite tenant FK (CASCADE)"
    shipments ||--o{ tms_operations : "composite tenant FK (CASCADE)"
    ndr_cases ||--o{ tms_operations : "composite tenant FK (SET NULL ndr_case_id)"
    tms_operations ||--o{ customer_opt_outs : "composite tenant FK (RESTRICT)"
    shipments ||--o{ conversations : "composite tenant FK (RESTRICT)"
    ndr_cases |o--o| conversations : "1:1 per tenant ndr_case (SET NULL ndr_case_id)"
    conversations ||--o{ conversation_messages : "composite tenant FK (CASCADE)"
    conversations ||--o{ conversation_notes : "composite tenant FK (CASCADE)"

    shipments {
        uuid id PK
        varchar(64) tms_key_hash
        varchar(64) awb
        varchar(64) delivery_status
        varchar(32) payment_mode
        int cod_amount
        varchar(120) customer_display_name
        varchar(64) customer_phone_hash
        varchar(32) customer_phone_masked
        varchar(100) address_city
        varchar(12) address_pincode
        boolean opted_out
        varchar(255) payment_link
    }

    ndr_cases {
        uuid id PK
        varchar(64) tms_key_hash
        uuid shipment_id FK
        varchar(64) ndr_id
        varchar(64) awb
        varchar(64) reason_code
        int attempt_no
        varchar(16) preferred_language
        varchar(32) ndr_status
    }

    tms_operations {
        uuid id PK
        varchar(64) tms_key_hash
        uuid shipment_id FK
        uuid ndr_case_id FK
        varchar(32) operation_type
        varchar(40) status
        varchar(128) idempotency_key
        varchar(64) request_fingerprint
        jsonb request_payload
        jsonb response_payload
        int attempt_count
    }

    customer_opt_outs {
        uuid id PK
        varchar(64) tms_key_hash
        varchar(64) customer_phone_hash
        varchar(64) awb
        uuid tms_operation_id FK
    }

    conversations {
        uuid id PK
        varchar(64) tms_key_hash
        uuid ndr_case_id FK
        uuid shipment_id FK
        varchar(64) awb
        varchar(32) status
        boolean human_takeover
        varchar(120) assigned_operator
        varchar(16) preferred_language
        int unread_operator_count
        varchar(64) customer_token_hash
    }

    conversation_messages {
        uuid id PK
        varchar(64) tms_key_hash
        uuid conversation_id FK
        varchar(24) sender_role
        text content
        varchar(16) language
        varchar(24) delivery_state
        varchar(128) idempotency_key
    }

    conversation_notes {
        uuid id PK
        varchar(64) tms_key_hash
        uuid conversation_id FK
        text note
        varchar(120) author_label
    }
```

---

## 3. Domain Separation Between Tables

ParcelResQ separates operational, customer-facing, internal, and audit concerns across seven distinct tables:

| Table | Purpose | Why Kept Separate |
|---|---|---|
| `shipments` | Current PII-minimized parcel snapshot (`awb`, city/pincode/landmark, masked name/phone, scheduled slot, `payment_link`, `opted_out`) | Authoritative synced state per `(tms_key_hash, awb)`; never stores raw phone numbers or street `line1` |
| `ndr_cases` | Individual delivery failure events (`ndr_id`, `reason_code`, `attempt_no`, `attempted_at`, `ndr_status`) | One shipment may accumulate multiple failed delivery attempts/NDR IDs |
| `tms_operations` | Durable outbox & execution ledger for outbound TMS mutations (`reattempt`, `address`, `payment_mode`, `rto`, `opt_out`) | Enforces atomic locking, idempotency conflict detection, crash recovery, and audit state independent of chat or UI |
| `customer_opt_outs` | Permanent suppression ledger keyed by `(tms_key_hash, customer_phone_hash)` | Ensures `STOP` blocks future recovery across **other AWBs** belonging to the same phone hash within a tenant |
| `conversations` | Top-level customer support thread linked `1:1` to an NDR case (and its shipment), tracking workflow state, `human_takeover`, language, and future customer token hash | Separates thread state & operator assignment from raw messages and TMS API mutations |
| `conversation_messages` | Customer-visible message stream (`customer`, `assistant`, `operator`, `system`) with backward-compatible delivery states (`received`, `sending`, `sent`, `persisted`, `accepted`, `delivered`, `read`, `failed`) | Ensures internal notes or unverified claims never accidentally leak to customer surfaces |
| `conversation_notes` | Operator-only team notes (`author_label`, `note`) | Isolated in a dedicated table and never returned by message endpoints or customer DTOs (`CustomerConversationView`) |

---

## 4. Detailed Table Specifications

### 4.1 `shipments` (`backend/app/features/ndr/models.py`)
- **Primary Key:** `id` (`UUID`)
- **Unique Constraints:** `uq_shipments_tenant_id` (`tms_key_hash`, `id`), `uq_shipments_tenant_awb` (`tms_key_hash`, `awb`)
- **Indexes:** `ix_shipments_tms_key_hash`, `ix_shipments_awb`, `ix_shipments_tenant_status` (`tms_key_hash`, `delivery_status`)
- **Columns:**

| Column | Type | Nullable | Default / Notes |
|---|---|---|---|
| `id` | `UUID` | `NOT NULL` | PK (`uuid4`) |
| `tms_key_hash` | `String(64)` | `NOT NULL` | Indexed tenant SHA-256 |
| `awb` | `String(64)` | `NOT NULL` | Waybill ID (indexed) |
| `brand` | `String(120)` | `NOT NULL` | D2C brand name |
| `delivery_status` | `String(64)` | `NOT NULL` | Default `"NDR"` |
| `payment_mode` | `String(32)` | `NOT NULL` | e.g., `COD`, `PREPAID_PENDING` |
| `cod_amount` | `Integer` | `NOT NULL` | Amount in INR |
| `customer_display_name` | `String(120)` | `NOT NULL` | Masked (`First L.`) |
| `customer_phone_hash` | `String(64)` | `NOT NULL` | SHA-256 of normalized 10 digits |
| `customer_phone_masked` | `String(32)` | `NOT NULL` | Masked (`91XXXXXX21`) |
| `address_city` | `String(100)` | `NOT NULL` | Non-street city |
| `address_pincode` | `String(12)` | `NOT NULL` | 6-digit pincode |
| `address_landmark` | `String(255)` | `NULL` | Landmark (never raw `line1`) |
| `items_summary` | `JSONB` | `NOT NULL` | Default `[]` (`[{sku, name, qty}]`) |
| `next_attempt_date` | `String(10)` | `NULL` | `YYYY-MM-DD` when scheduled |
| `next_attempt_slot` | `String(20)` | `NULL` | `morning` / `afternoon` / `evening` |
| `opted_out` | `Boolean` | `NOT NULL` | Default `False`; **monotonic on upsert** (`shipments.opted_out OR excluded.opted_out` in `upsert_ndr_batch()`, so local `True` never resets to `False` on TMS sync lag) |
| `payment_link` | `String(255)` | `NULL` | Validated HTTPS link only (`<= 255`) |
| `last_synced_at`, `created_at`, `updated_at` | `DateTime(timezone=True)` | `NOT NULL` | `now()` defaults |

---

### 4.2 `ndr_cases` (`backend/app/features/ndr/models.py`)
- **Primary Key:** `id` (`UUID`)
- **Foreign Key:** `fk_ndr_cases_tenant_shipment` (`["tms_key_hash", "shipment_id"]` -> `["shipments.tms_key_hash", "shipments.id"]`, `ON DELETE CASCADE`)
- **Unique Constraints:** `uq_ndr_cases_tenant_id` (`tms_key_hash`, `id`), `uq_ndr_cases_tenant_ndr_id` (`tms_key_hash`, `ndr_id`)
- **Indexes:** `ix_ndr_cases_tms_key_hash`, `ix_ndr_cases_tenant_awb` (`tms_key_hash`, `awb`), `ix_ndr_cases_tenant_filters` (`tms_key_hash`, `ndr_status`, `reason_code`, `preferred_language`)
- **Columns:** `id`, `shipment_id`, `tms_key_hash`, `ndr_id`, `awb`, `reason_code` (`String(64)`), `courier_remark` (`String(255)`), `attempt_no` (`Integer`), `attempted_at` (`DateTime(timezone=True)`), `preferred_language` (`String(16)`, nullable), `ndr_status` (`String(32)`, default `"open"`), `ingestion_source` (`String(32)`), `created_at`, `updated_at`.

---

### 4.3 `tms_operations` (`backend/app/features/recovery/models.py`)
- **Primary Key:** `id` (`UUID`)
- **Foreign Keys:**
  - `fk_tms_operations_tenant_shipment`: `["tms_key_hash", "shipment_id"]` -> `["shipments.tms_key_hash", "shipments.id"]`, `ON DELETE CASCADE`
  - `fk_tms_operations_tenant_ndr_case`: `["tms_key_hash", "ndr_case_id"]` -> `["ndr_cases.tms_key_hash", "ndr_cases.id"]`, **`ON DELETE SET NULL (ndr_case_id)`** *(PostgreSQL column-list syntax preserving tenant integrity when optional `ndr_case_id` is nulled)*
- **Unique Constraints:** `uq_tms_operations_tenant_id` (`tms_key_hash`, `id`), `uq_tms_operations_tenant_idempotency` (`tms_key_hash`, `idempotency_key`)
- **Indexes:** `ix_tms_operations_tenant_awb`, `ix_tms_operations_tenant_status`, `ix_tms_operations_type_created`, `ix_tms_operations_pending_dispatch` (`status`, `operation_type`, `created_at` — Stage 5.2B Phase 1 durable unfinished-op discovery)
- **Columns:** `id`, `tms_key_hash`, `shipment_id`, `awb`, `ndr_case_id` (nullable), `operation_type` (`String(32)`), `status` (`String(40)`, 7-state `OperationStatus`), `idempotency_key` (`String(128)`), `request_fingerprint` (`String(64)`), `request_payload` (`JSONB` with `line1` redacted), `response_payload` (`JSONB`, nullable, with `line1` redacted and `payment_link` HTTPS-validated), `attempt_count` (`Integer`), `last_error_code` (`String(64)`, nullable), `last_error_message` (`Text`, nullable, redacted), `started_at`, `completed_at`, `reconciled_at`, `next_retry_at` *(Stage 5.2B Phase 1 durable backoff timestamp)* (all nullable `DateTime(timezone=True)`), `reconciliation_outcome` (`String(64)`, nullable), `audit_metadata` (`JSONB`), `created_at`, `updated_at`.
- **Deferred Column Decision (`dispatched_at`):** Intentionally **not** added in Phase 1. `started_at` records `PENDING -> IN_PROGRESS`, and crash safety still requires treating any crashed `IN_PROGRESS` row as potentially dispatched after `120s` (a process can crash between writing bytes to the socket and committing `dispatched_at`).

---

### 4.4 `customer_opt_outs` (`backend/app/features/recovery/models.py`)
- **Primary Key:** `id` (`UUID`)
- **Foreign Key:** `fk_opt_outs_tenant_operation` (`["tms_key_hash", "tms_operation_id"]` -> `["tms_operations.tms_key_hash", "tms_operations.id"]`, `ON DELETE RESTRICT`)
- **Unique Constraint:** `uq_opt_outs_tenant_phone` (`tms_key_hash`, `customer_phone_hash`)
- **Index:** `ix_opt_outs_tenant_awb` (`tms_key_hash`, `awb`)
- **Columns:** `id`, `tms_key_hash`, `customer_phone_hash`, `awb`, `tms_operation_id`, `opted_out_at`.

---

### 4.5 `conversations` (`backend/app/features/conversations/models.py`)
- **Primary Key:** `id` (`UUID`)
- **Foreign Keys:**
  - `fk_conversations_tenant_shipment`: `["tms_key_hash", "shipment_id"]` -> `["shipments.tms_key_hash", "shipments.id"]`, `ON DELETE RESTRICT`
  - `fk_conversations_tenant_ndr_case`: `["tms_key_hash", "ndr_case_id"]` -> `["ndr_cases.tms_key_hash", "ndr_cases.id"]`, `ON DELETE SET NULL (ndr_case_id)`
  - `fk_conversations_tenant_active_tms_op`: `["tms_key_hash", "active_tms_operation_id"]` -> `["tms_operations.tms_key_hash", "tms_operations.id"]`, `ON DELETE SET NULL (active_tms_operation_id)` *(Stage 5.2B Phase 1 — composite tenant FK preventing cross-tenant operation links)*
- **Unique Constraints & Partial Unique Index:**
  - `uq_conversations_tenant_id` (`tms_key_hash`, `id`)
  - `uq_conversations_tenant_ndr_case` (`tms_key_hash`, `ndr_case_id`) — enforces at most 1 conversation per NDR case per tenant
  - `uq_conversations_customer_token_hash` (partial `UNIQUE` on `customer_token_hash WHERE customer_token_hash IS NOT NULL`)
- **Check Constraints:**
  - `ck_conversations_unread_non_negative`: `unread_operator_count >= 0`
  - `ck_conversations_status_valid`: `status IN ('active', 'awaiting_customer', 'awaiting_operator', 'resolved')`
  - `ck_conversations_preferred_language_valid`: `preferred_language IN ('en', 'hi', 'hinglish', 'ta')`
  - `ck_conversations_lease_gen_non_negative`: `lease_generation >= 0`
  - `ck_conversations_state_version_non_negative`: `state_version >= 0`
  - `ck_conversations_workflow_stage_valid`: `workflow_stage IN ('initial', 'collecting_details', 'awaiting_confirmation', 'executing', 'awaiting_reconciliation', 'completed_recovery', 'escalated', 'closed_opt_out', 'closed_polite')`
  - `ck_conversations_pending_action_ver_non_negative`: `pending_action_version >= 0`
  - `ck_conversations_pending_action_type_valid`: `pending_action_type IS NULL OR pending_action_type IN ('reattempt', 'address', 'prepaid', 'rto')`
  - `ck_conversations_clarification_non_negative`: `clarification_count >= 0`
  - `ck_conversations_reminder_count_bounds`: `reminder_count >= 0 AND reminder_count <= 1`
- **Indexes:** `ix_conversations_tenant_activity`, `ix_conversations_tenant_status_activity`, `ix_conversations_tenant_takeover`, `ix_conversations_tenant_shipment`, `ix_conversations_tenant_awb`, plus partial indexes `ix_conversations_lease_expiry` (`processing_lease_expires_at WHERE processing_lease_id IS NOT NULL`), `ix_conversations_reminder_due` (`reminder_due_at WHERE reminder_count = 0 AND reminder_due_at IS NOT NULL`), `ix_conversations_tenant_active_op` (`tms_key_hash, active_tms_operation_id WHERE active_tms_operation_id IS NOT NULL`).
- **Key Columns:** `status` (default `'active'`), `human_takeover` (default `false`), `assigned_operator` (`String(120)`), `taken_over_at`, `preferred_language` (default `'en'`), `unread_operator_count` (default `0`), `last_message_preview` (`String(200)`), `last_message_at`, `customer_token_hash` (`String(64)`, nullable), `customer_token_expires_at`, `resolved_at`.
- **Stage 5.2B Phase 1 Orchestration Columns:** `processing_lease_id` (`UUID`, nullable), `lease_generation` (`BigInteger`, `NOT NULL`, default `0`), `processing_lease_expires_at` (`DateTime(tz)`, nullable), `state_version` (`BigInteger`, `NOT NULL`, default `0`), `workflow_stage` (`String(40)`, `NOT NULL`, default `'initial'`), `pending_action_version` (`Integer`, `NOT NULL`, default `0`), `pending_action_type` (`String(32)`, nullable), `pending_action_fingerprint` (`String(64)`, nullable), `pending_action_payload` (`JSONB`, nullable — non-PII normalized slots only), `pending_address_draft_ciphertext` (`Text`, nullable — AES-256-GCM ciphertext only; key provisioned separately via `ADDRESS_DRAFT_ENCRYPTION_KEY`, never `OPERATOR_AUTH_SECRET` or DB storage), `pending_action_expires_at` (`DateTime(tz)`, nullable), `clarification_count` (`Integer`, `NOT NULL`, default `0`), `handoff_reason` (`String(120)`, nullable), `reminder_count` (`Integer`, `NOT NULL`, default `0`), `reminder_due_at`, `next_reminder_at`, `reminder_sent_at` (all nullable `DateTime(tz)`), `active_tms_operation_id` (`UUID`, nullable).

---

### 4.6 `conversation_messages` (`backend/app/features/conversations/models.py`)
- **Primary Key:** `id` (`UUID`)
- **Foreign Key:** `fk_conv_messages_tenant_conversation` (`["tms_key_hash", "conversation_id"]` -> `["conversations.tms_key_hash", "conversations.id"]`, `ON DELETE CASCADE`)
- **Check Constraints:**
  - `ck_conv_messages_sender_role`: `sender_role IN ('customer', 'assistant', 'operator', 'system')`
  - `ck_conv_messages_delivery_state`: `delivery_state IN ('received', 'sending', 'sent', 'persisted', 'accepted', 'delivered', 'read', 'failed')` *(legacy `sending` and `sent` preserved for backward compatibility with Stage 4B services/tests and operator inbox UI; `persisted`, `accepted`, `delivered`, `read` added for Stage 5.2+ honest delivery tracking)*
  - `ck_conv_messages_language_valid`: `language IS NULL OR language IN ('en', 'hi', 'hinglish', 'ta')`
  - `ck_conv_messages_content_length`: `char_length(content) >= 1 AND char_length(content) <= 12288` *(expanded in `c8d1f4e2a9b7` for AES-256-GCM envelopes `msgenc:v1:<key_id_8hex>:<base64url(nonce_12 || ct || tag_16)>`; plaintext limit remains `2000` chars in application validation)*
- **Encryption at Rest (`backend/app/features/conversations/message_crypto.py`):** All new messages written through `ConversationService` and `SecureConversationOrchestrator` are encrypted with dedicated `MESSAGE_ENCRYPTION_KEY` (32 bytes, separate from `ADDRESS_DRAFT_ENCRYPTION_KEY` and all auth/DB/TMS secrets) and AAD `parcelresq:conv-msg:v1:<tms_key_hash>:<conversation_id>:<sender_role>`. Optional `MESSAGE_ENCRYPTION_PREVIOUS_KEYS` supports decrypt-only rotation. Writes fail closed when the key is missing, malformed, or reused. Rows written prior to Phase 5 (without the `msgenc:` prefix) remain readable with `is_legacy_plaintext=True` until migrated.
- **Indexes:** `ix_conv_messages_tenant_conv_created` (`tms_key_hash`, `conversation_id`, `created_at`, `id`), partial unique `uq_conv_messages_tenant_conv_idempotency` (`tms_key_hash`, `conversation_id`, `idempotency_key WHERE idempotency_key IS NOT NULL`).

---

### 4.7 `conversation_notes` (`backend/app/features/conversations/models.py`)
- **Primary Key:** `id` (`UUID`)
- **Foreign Key:** `fk_conv_notes_tenant_conversation` (`["tms_key_hash", "conversation_id"]` -> `["conversations.tms_key_hash", "conversations.id"]`, `ON DELETE CASCADE`)
- **Check Constraint:** `ck_conv_notes_note_length` (`char_length(note) >= 1 AND char_length(note) <= 2000`)
- **Index:** `ix_conv_notes_tenant_conv_created` (`tms_key_hash`, `conversation_id`, `created_at`, `id`).

---

## 5. Migration Safety, Retention & Legacy Plaintext Backfill (`6ec6fb055bb9`, `29bc7a35d542`, `c8d1f4e2a9b7`)

- **`6ec6fb055bb9`:** Runs `assert_tenant_fk_consistency()` across all four legacy parent relationships (`ndr_cases -> shipments`, `tms_operations -> shipments`, `tms_operations -> ndr_cases`, `customer_opt_outs -> tms_operations`) prior to altering constraints. If any orphan or cross-tenant `tms_key_hash` mismatch exists, the migration aborts cleanly before modifying DDL. Both `upgrade()` and `downgrade()` preserve database integrity.
- **`29bc7a35d542` (Stage 5.2B Phase 1):** Purely additive with explicit `server_default`s so pre-existing `conversations` and `tms_operations` rows migrate safely without NULL violations. In `downgrade()`, dropping the added columns discards any values stored in them (safe before Phase 2+ writes those fields or after export), and an online pre-check aborts with `RuntimeError` if any `conversation_messages` rows use the new delivery states (`persisted`, `accepted`, `delivered`, `read`).
- **`c8d1f4e2a9b7` (Stage 5.2B Phase 5):** Alters only `ck_conv_messages_content_length` from `1..2000` to `1..12288` without rewriting existing legacy plaintext rows. `downgrade()` executes an online pre-check and refuses with `RuntimeError` if any row in `conversation_messages` exceeds `2000` characters (preventing silent truncation or constraint failure for encrypted envelopes).

### 5.1 Conversation Message Retention & Deletion Policy (Implemented in Phase 6)
- **Configured Retention Window:** `MESSAGE_RETENTION_DAYS` defaults to **`90` days** (configurable `7..730` days in `app/core/config.py`) post-conversation resolution (`conversations.resolved_at`).
- **Automated Purge Job (`MessageMaintenanceService.purge_expired_messages`):** Exposed via `POST /api/automation/maintenance/retention-purge`. Deletes **only** `conversation_messages` belonging to `status='resolved'` conversations older than `MESSAGE_RETENTION_DAYS` where `legal_hold IS FALSE` and `workflow_stage NOT IN ('executing', 'awaiting_reconciliation')`. Always preserves `tms_operations` and `customer_opt_outs` so `STOP` and audit trails remain permanent. Records aggregate counts only in `automation_job_runs`.

### 5.2 Legacy Plaintext Backfill (Implemented in Phase 6)
- **`MessageMaintenanceService.backfill_encrypt_legacy_messages`:** Exposed via `POST /api/automation/maintenance/encrypt-legacy`. Fails closed immediately (`status='stopped'`, `error_code='MESSAGE_KEY_MISSING'`) when `MESSAGE_ENCRYPTION_KEY` is missing or invalid. Scans unencrypted rows in bounded `FOR UPDATE SKIP LOCKED` batches, encrypts with exact `(tms_key_hash, conversation_id, sender_role)` AAD binding, **round-trip decrypts and verifies plaintext equality BEFORE updating**, never logs plaintext bodies, and records aggregate counts in `automation_job_runs`.

### 5.3 Phase 6 Durable Automation Tables (`f2a9c4b7d1e3`)
- `ndr_backfill_jobs` — page checkpoints, counters, redacted error info, crash-recoverable lease, partial unique index `uq_ndr_backfill_active_tenant_status` (`WHERE status IN ('pending', 'running')`).
- `ndr_ingestion_state` — unique `(tms_key_hash, source_key)` polling checkpoint and non-overlapping lease.
- `recovery_activation_decisions` — composite tenant FKs (`ndr_cases`, `shipments`, `conversations`), decision/reason audit, partial unique index `uq_recovery_activation_activated_case` (`WHERE decision = 'activated'`).
- `conversation_reminder_attempts` — composite tenant FK to `conversations`, `CHECK (reminder_seq = 1)`, unique `(tms_key_hash, conversation_id, reminder_seq)` preventing duplicate reminders.
- `automation_controls` — durable global (`'global'`) and per-tenant (`'tenant:<hash>'`) kill switch (`automated_contact_paused` default `true`).
- `automation_job_runs` — aggregate-only execution counts and metadata (`zero PII/plaintext`).
