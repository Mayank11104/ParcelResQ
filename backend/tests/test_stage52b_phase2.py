"""Stage 5.2B Phase 2 regression & concurrency test suite.

Covers all 30 required Phase 2 guarantees offline using FakeDelliveryTMSTransport
and isolated PostgreSQL test DB (`parcelresq_test`):
- Part A: Contract-aware HTTP 4xx classification across /reattempt, /address,
  /payment-mode, /opt-out (verified pre-mutation codes, auth rejection, 409,
  undocumented 4xx, timeout, exhausted 5xx, invalid payment link, reconciliation).
- Part B: Durable PostgreSQL operation discovery, restart recovery, next_retry_at
  scheduling, stale IN_PROGRESS handling, bounded auto-reconciliation, and
  single-winner concurrent claims (PENDING and stale IN_PROGRESS).
- Part C: Atomic local-first Tx_STOP, ConversationService integration, token
  revocation, draft clearing, single persisted confirmation, crash recovery,
  concurrent/repeated STOP idempotency, TMS failure immunity, monotonic NDR
  refresh, cross-shipment phone-hash suppression, zero LLM/auto replies after
  opt-out, and human_takeover preservation.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url

from app.core.config import Settings
from app.core.database import create_engine_and_sessionmaker
from app.features.conversations.exceptions import InvalidConversationTransitionError
from app.features.conversations.models import Conversation, ConversationMessage
from app.features.conversations.service import ConversationService, detect_stop_command
from app.features.ndr.models import NdrCase, Shipment
from app.features.ndr.repository import upsert_ndr_batch
from app.features.recovery.dispatcher import TmsOperationDispatcher
from app.features.recovery.models import CustomerOptOut, TmsOperation
from app.features.recovery.repository import (
    discover_unfinished_operations,
    get_operation_by_id,
)
from app.features.recovery.service import RecoveryService
from app.features.recovery.state_machine import OperationStatus
from app.integrations.dellivery_tms import (
    AddressUpdateRequest,
    DelliveryTMSClient,
    NdrEventItem,
    PerKeyRateLimiterRegistry,
    ReattemptRequest,
    ShipmentDetail,
    TMSOperationResult,
    classify_tms_write_error,
    is_confirmed_write_failure,
)
from app.shared.enums import OperationOutcomeState, RequestPriority
from app.shared.dependencies import TenantContext
from app.shared.security import hash_api_key, mask_api_key
from tests.fakes.fake_tms import FakeDelliveryTMSTransport, FaultAction

BACKEND_DIR = Path(__file__).resolve().parents[1]
TENANT_A_KEY = "tms_phase2_tenant_a_0001"
TENANT_B_KEY = "tms_phase2_tenant_b_0002"
TENANT_A_HASH = hash_api_key(TENANT_A_KEY)
TENANT_B_HASH = hash_api_key(TENANT_B_KEY)


def _build_test_db_url() -> str:
    base_url = Settings().require_database_url()
    test_url = make_url(base_url).set(database="parcelresq_test")
    assert test_url.database == "parcelresq_test"
    return test_url.render_as_string(hide_password=False)


async def _ensure_test_database(test_url: str) -> None:
    parsed = make_url(test_url)
    admin_conn = await asyncpg.connect(
        user=parsed.username,
        password=parsed.password,
        database="postgres",
        host=parsed.host,
        port=parsed.port or 5432,
        timeout=5,
    )
    try:
        exists = await admin_conn.fetchval(
            "SELECT 1 FROM pg_database WHERE datname = $1", "parcelresq_test"
        )
        if not exists:
            await admin_conn.execute('CREATE DATABASE "parcelresq_test"')
    finally:
        await admin_conn.close()


def _make_tenant(raw_key: str) -> TenantContext:
    return TenantContext(
        tms_key_hash=hash_api_key(raw_key),
        masked_key=mask_api_key(raw_key),
        _api_key=SecretStr(raw_key),
    )


def _make_tms_client(
    fake_tms: FakeDelliveryTMSTransport,
    *,
    max_retries: int = 1,
) -> tuple[DelliveryTMSClient, httpx.AsyncClient]:
    async def fast_sleep(_: float) -> None:
        return None

    limiter = PerKeyRateLimiterRegistry(
        rpm_limit=100, window_seconds=60.0, sleep_fn=fast_sleep
    )
    hc = httpx.AsyncClient(
        base_url="https://d2fx6o52qv8n2b.cloudfront.net",
        transport=fake_tms,
        timeout=5.0,
    )
    client = DelliveryTMSClient(
        base_url="https://d2fx6o52qv8n2b.cloudfront.net",
        default_api_key=TENANT_A_KEY,
        rate_limiter=limiter,
        http_client=hc,
        max_retries=max_retries,
        retry_base_seconds=0.01,
        retry_max_seconds=0.05,
        sleep_fn=fast_sleep,
        jitter_fn=lambda _lo, _hi: 0.0,
    )
    return client, hc


@pytest.fixture(scope="module")
def phase2_migrated_db_url() -> str:
    test_url = _build_test_db_url()
    asyncio.run(_ensure_test_database(test_url))
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", test_url)
    alembic_command.upgrade(cfg, "head")
    return test_url


@pytest.fixture()
async def db_session_factory(phase2_migrated_db_url: str):
    engine, session_factory = create_engine_and_sessionmaker(phase2_migrated_db_url)
    truncate_sql = text(
        "TRUNCATE TABLE conversation_notes, conversation_messages, "
        "conversations, customer_opt_outs, tms_operations, ndr_cases, shipments CASCADE"
    )
    async with session_factory() as session:
        await session.execute(truncate_sql)
        await session.commit()
    try:
        yield session_factory
    finally:
        async with session_factory() as session:
            await session.execute(truncate_sql)
            await session.commit()
        await engine.dispose()


async def _seed_shipment_ndr_conv(
    session_factory,
    fake_tms: FakeDelliveryTMSTransport,
    *,
    api_key: str = TENANT_A_KEY,
    awb: str,
    ndr_id: str,
    phone_hash: str | None = None,
    preferred_language: str = "en",
    with_conversation: bool = True,
    with_pending_draft: bool = False,
) -> tuple[UUID, UUID, UUID | None]:
    tms_key_hash = hash_api_key(api_key)
    fake_tms.seed_ndr(
        ndr_id=ndr_id,
        awb=awb,
        reason_code="CUSTOMER_NOT_REACHABLE",
        preferred_language=preferred_language,
        city="Bengaluru",
        pincode="560038",
    )
    resolved_phone_hash = phone_hash or hash_api_key(f"phone_{awb}_{tms_key_hash[:6]}")

    async with session_factory() as session:
        ship = Shipment(
            tms_key_hash=tms_key_hash,
            awb=awb,
            brand="TestBrand",
            delivery_status="NDR",
            payment_mode="COD",
            cod_amount=799,
            customer_display_name="T*** C***",
            customer_phone_hash=resolved_phone_hash,
            customer_phone_masked="91XXXXXX21",
            address_city="Bengaluru",
            address_pincode="560038",
            items_summary=[{"sku": "SKU-1", "qty": 1}],
        )
        session.add(ship)
        await session.flush()

        ndr = NdrCase(
            shipment_id=ship.id,
            tms_key_hash=tms_key_hash,
            ndr_id=ndr_id,
            awb=awb,
            reason_code="CUSTOMER_NOT_REACHABLE",
            courier_remark="Not reachable",
            attempt_no=1,
            attempted_at=datetime.now(timezone.utc),
            preferred_language=preferred_language,
            ndr_status="open",
            ingestion_source="polling",
        )
        session.add(ndr)
        await session.flush()

        conv_id: UUID | None = None
        if with_conversation:
            now = datetime.now(timezone.utc)
            conv = Conversation(
                tms_key_hash=tms_key_hash,
                shipment_id=ship.id,
                ndr_case_id=ndr.id,
                awb=awb,
                preferred_language=preferred_language,
                status="awaiting_customer",
                workflow_stage="awaiting_confirmation" if with_pending_draft else "initial",
                customer_token_hash=hash_api_key(f"cust_tok_{awb}") if with_pending_draft else None,
                customer_token_expires_at=(now + timedelta(hours=24)) if with_pending_draft else None,
                pending_address_draft_ciphertext="v1:encrypted_secret_draft" if with_pending_draft else None,
                pending_action_type="address" if with_pending_draft else None,
                pending_action_fingerprint=("a" * 64) if with_pending_draft else None,
                pending_action_payload={"slot": "afternoon"} if with_pending_draft else None,
                pending_action_expires_at=(now + timedelta(minutes=30)) if with_pending_draft else None,
                reminder_due_at=(now + timedelta(hours=2)) if with_pending_draft else None,
                next_reminder_at=(now + timedelta(hours=2)) if with_pending_draft else None,
                processing_lease_id=uuid4() if with_pending_draft else None,
                processing_lease_expires_at=(now + timedelta(seconds=45)) if with_pending_draft else None,
            )
            session.add(conv)
            await session.flush()
            conv_id = conv.id

        await session.commit()
        return ship.id, ndr.id, conv_id


# ----------------------------------------------------------------------
# PART A — Contract-Aware HTTP 4xx Classification Tests (#1–#7)
# ----------------------------------------------------------------------


def test_classify_tms_write_error_matrix() -> None:
    """Verify strict contract-aware helper never blanket-maps 400/404/409/422."""
    # Auth failures prior to execution -> CONFIRMED_FAILURE
    for op_type in ("reattempt", "address", "payment_mode", "rto", "opt_out"):
        assert is_confirmed_write_failure(op_type, 401, "UNAUTHORIZED") is True
        assert is_confirmed_write_failure(op_type, 403, "FORBIDDEN") is True
        assert classify_tms_write_error(op_type, 409, "CONFLICT") == OperationOutcomeState.UNKNOWN_PENDING_RECONCILIATION
        assert classify_tms_write_error(op_type, 409, "BAD_DATE") == OperationOutcomeState.UNKNOWN_PENDING_RECONCILIATION
        assert classify_tms_write_error(op_type, 404, "NOT_FOUND") == OperationOutcomeState.UNKNOWN_PENDING_RECONCILIATION
        assert classify_tms_write_error(op_type, 422, "UNDOCUMENTED_CODE") == OperationOutcomeState.UNKNOWN_PENDING_RECONCILIATION
        assert classify_tms_write_error(op_type, 400, None) == OperationOutcomeState.UNKNOWN_PENDING_RECONCILIATION
        assert classify_tms_write_error(op_type, 418, "TEAPOT") == OperationOutcomeState.UNKNOWN_PENDING_RECONCILIATION
        assert classify_tms_write_error(op_type, None, None) == OperationOutcomeState.UNKNOWN_PENDING_RECONCILIATION

    # Only live-verified reattempt codes on 400/422 are confirmed pre-mutation failures
    assert classify_tms_write_error("reattempt", 422, "SUNDAY") == OperationOutcomeState.CONFIRMED_FAILURE
    assert classify_tms_write_error("reattempt", 422, "BAD_DATE") == OperationOutcomeState.CONFIRMED_FAILURE
    assert classify_tms_write_error("address", 422, "BAD_DATE") == OperationOutcomeState.UNKNOWN_PENDING_RECONCILIATION
    assert classify_tms_write_error("opt_out", 422, "BAD_DATE") == OperationOutcomeState.UNKNOWN_PENDING_RECONCILIATION


@pytest.mark.parametrize(
    "endpoint,op_type",
    [
        ("reattempt", "reattempt"),
        ("address", "address"),
        ("payment-mode", "payment_mode"),
        ("opt-out", "opt_out"),
    ],
)
async def test_client_ambiguous_409_and_undocumented_4xx_trigger_reconciliation(
    endpoint: str,
    op_type: str,
) -> None:
    """Tests #1 & #2 across /reattempt, /address, /payment-mode, /opt-out."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    awb = f"DLV_4XX_{endpoint}"
    fake.seed_ndr(ndr_id=f"NDR_{endpoint}", awb=awb)
    client, hc = _make_tms_client(fake, max_retries=0)

    async def _invoke(target_awb: str):
        if op_type == "reattempt":
            return await client.schedule_reattempt(
                target_awb, ReattemptRequest(date="2026-12-25", slot="morning", note="ok")
            )
        if op_type == "address":
            return await client.update_address(
                target_awb,
                AddressUpdateRequest(
                    line1="Flat 101, Lake View",
                    landmark="Metro Gate",
                    city="Bengaluru",
                    pincode="560038",
                ),
            )
        if op_type == "payment_mode":
            return await client.switch_to_prepaid(target_awb)
        return await client.register_opt_out(target_awb)

    async with hc:
        # A. Ambiguous 409 without mutation reflected -> reconciliation runs -> UNKNOWN
        fake.enqueue_fault(
            "POST",
            f"/v1/shipments/{awb}/{endpoint}",
            FaultAction(
                status_code=409,
                body={"error": {"code": "IDEMPOTENCY_CONFLICT", "message": "Already processing"}},
            ),
        )
        r409 = await _invoke(awb)
        assert r409.outcome_state == OperationOutcomeState.UNKNOWN_PENDING_RECONCILIATION
        assert r409.error_code == "IDEMPOTENCY_CONFLICT"
        assert r409.reconciled_from_shipment is not None
        assert any(
            r["method"] == "GET" and r["path"] == f"/v1/shipments/{awb}"
            for r in fake.request_log
        )

        # B. Undocumented 422 where TMS had NOT applied mutation -> UNKNOWN (not FAILED)
        fake.request_log.clear()
        fake.enqueue_fault(
            "POST",
            f"/v1/shipments/{awb}/{endpoint}",
            FaultAction(
                status_code=422,
                body={"error": {"code": "CUSTOM_UNDOCUMENTED", "message": "Unexpected"}},
            ),
        )
        r422 = await _invoke(awb)
        assert r422.outcome_state == OperationOutcomeState.UNKNOWN_PENDING_RECONCILIATION
        assert r422.error_code == "CUSTOM_UNDOCUMENTED"
        assert any(
            r["method"] == "GET" and r["path"] == f"/v1/shipments/{awb}"
            for r in fake.request_log
        )

        # C. Ambiguous 409 where TMS DID apply mutation -> reconciled SUCCEEDED (Test #7)
        fake.enqueue_fault(
            "POST",
            f"/v1/shipments/{awb}/{endpoint}",
            FaultAction(
                status_code=409,
                commit_before_fault=True,
                body={"error": {"code": "ALREADY_PROCESSED", "message": "Duplicate"}},
            ),
        )
        r409_ok = await _invoke(awb)
        assert r409_ok.outcome_state == OperationOutcomeState.CONFIRMED_SUCCESS
        assert r409_ok.reconciled_from_shipment is not None


async def test_client_verified_422_auth_timeout_5xx_and_invalid_payment_link() -> None:
    """Tests #3, #4, #5, #6 directly on DelliveryTMSClient."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    fake.seed_ndr(ndr_id="NDR_CL", awb="DLV_CL")
    client, hc = _make_tms_client(fake, max_retries=1)

    async with hc:
        # Documented pre-mutation validation (SUNDAY & BAD_DATE) -> CONFIRMED_FAILURE (no GET recon)
        r_sun = await client.schedule_reattempt(
            "DLV_CL", ReattemptRequest(date="2026-12-27", slot="morning", note="sun")
        )
        assert r_sun.outcome_state == OperationOutcomeState.CONFIRMED_FAILURE
        assert r_sun.error_code == "SUNDAY"
        assert not any(r["method"] == "GET" for r in fake.request_log)

        r_bad = await client.schedule_reattempt(
            "DLV_CL", ReattemptRequest(date="2026-12-30", slot="morning", note="bad")
        )
        assert r_bad.outcome_state == OperationOutcomeState.CONFIRMED_FAILURE
        assert r_bad.error_code == "BAD_DATE"

        # Auth failure -> CONFIRMED_FAILURE
        r_auth = await client.register_opt_out("DLV_CL", api_key="invalid_key")
        assert r_auth.outcome_state == OperationOutcomeState.CONFIRMED_FAILURE
        assert r_auth.last_http_status == 401

        # Timeout after dispatch -> UNKNOWN_PENDING_RECONCILIATION
        for _ in range(2):
            fake.enqueue_fault(
                "POST",
                "/v1/shipments/DLV_CL/opt-out",
                FaultAction(raise_exc=httpx.ReadTimeout),
            )
        r_to = await client.register_opt_out("DLV_CL")
        assert r_to.outcome_state == OperationOutcomeState.UNKNOWN_PENDING_RECONCILIATION

        # Exhausted 5xx -> UNKNOWN_PENDING_RECONCILIATION
        for _ in range(2):
            fake.enqueue_fault(
                "POST",
                "/v1/shipments/DLV_CL/reattempt",
                FaultAction(status_code=503),
            )
        r_5xx = await client.schedule_reattempt(
            "DLV_CL", ReattemptRequest(date="2026-12-25", slot="afternoon", note="503")
        )
        assert r_5xx.outcome_state == OperationOutcomeState.UNKNOWN_PENDING_RECONCILIATION

        # Invalid payment link -> UNKNOWN_PENDING_RECONCILIATION (never false success)
        fake.enqueue_fault(
            "POST",
            "/v1/shipments/DLV_CL/payment-mode",
            FaultAction(
                status_code=200,
                body={
                    "awb": "DLV_CL",
                    "status": "NDR",
                    "payment_mode": "PREPAID_PENDING",
                    "payment_link": "javascript:alert(1)",
                    "opted_out": False,
                    "address": {"line1": "108 Civil Lines", "city": "Bengaluru", "pincode": "560038"},
                },
            ),
        )
        r_link = await client.switch_to_prepaid("DLV_CL")
        assert r_link.outcome_state == OperationOutcomeState.UNKNOWN_PENDING_RECONCILIATION
        assert r_link.error_code == "INVALID_PAYMENT_LINK"
        assert r_link.data is None


async def test_recovery_service_rejects_blanket_confirmed_failure_from_caller(
    db_session_factory,
) -> None:
    """RecoveryService independently enforces contract-aware 4xx classification."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    ship_id, ndr_id, _ = await _seed_shipment_ndr_conv(
        db_session_factory, fake, awb="DLV_SVC_GUARD", ndr_id="NDR_SVC_GUARD", with_conversation=False
    )
    tenant = _make_tenant(TENANT_A_KEY)
    client, hc = _make_tms_client(fake)
    svc = RecoveryService()

    async with db_session_factory() as session:
        op = TmsOperation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ship_id,
            ndr_case_id=ndr_id,
            awb="DLV_SVC_GUARD",
            operation_type="opt_out",
            status=OperationStatus.IN_PROGRESS.value,
            idempotency_key="prq-guard-key",
            request_fingerprint="f" * 64,
            request_payload={},
            attempt_count=1,
            started_at=datetime.now(timezone.utc),
        )
        session.add(op)
        await session.commit()
        op_id = op.id

    async with hc, db_session_factory() as session:
        bogus_failure = TMSOperationResult(
            outcome_state=OperationOutcomeState.CONFIRMED_FAILURE,
            idempotency_key="prq-guard-key",
            attempts=1,
            last_http_status=422,
            error_code="UNDOCUMENTED_OPTOUT_ERR",
            error_message="Ambiguous rejection",
        )
        persisted = await svc._persist_tms_outcome(
            session,
            tenant=tenant,
            operation_id=op_id,
            tms_result=bogus_failure,
            tms_client=client,
            awb="DLV_SVC_GUARD",
        )
        await session.commit()
        assert persisted.status == OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value
        assert persisted.next_retry_at is not None


# ----------------------------------------------------------------------
# PART B — Durable Operation Discovery & Dispatch Tests (#8–#15)
# ----------------------------------------------------------------------


async def test_durable_discovery_restart_backoff_and_reconciliation(
    db_session_factory,
) -> None:
    """Tests #8, #9, #10, #11, #12, #15."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    ship_pending, _, _ = await _seed_shipment_ndr_conv(
        db_session_factory, fake, awb="DLV_P", ndr_id="NDR_P", with_conversation=False
    )
    ship_future, _, _ = await _seed_shipment_ndr_conv(
        db_session_factory, fake, awb="DLV_FUT", ndr_id="NDR_FUT", with_conversation=False
    )
    ship_stale, _, _ = await _seed_shipment_ndr_conv(
        db_session_factory, fake, awb="DLV_STALE", ndr_id="NDR_STALE", with_conversation=False
    )
    ship_unk, _, _ = await _seed_shipment_ndr_conv(
        db_session_factory, fake, awb="DLV_UNK", ndr_id="NDR_UNK", with_conversation=False
    )

    now = datetime.now(timezone.utc)
    async with db_session_factory() as session:
        op_pending = TmsOperation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ship_pending,
            awb="DLV_P",
            operation_type="opt_out",
            status=OperationStatus.PENDING.value,
            idempotency_key="prq-pend-001",
            request_fingerprint="1" * 64,
            request_payload={},
            attempt_count=0,
        )
        op_future = TmsOperation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ship_future,
            awb="DLV_FUT",
            operation_type="reattempt",
            status=OperationStatus.PENDING.value,
            idempotency_key="prq-fut-001",
            request_fingerprint="2" * 64,
            request_payload={"date": "2026-12-25", "slot": "morning", "note": "later"},
            next_retry_at=now + timedelta(minutes=10),
            attempt_count=0,
        )
        op_stale = TmsOperation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ship_stale,
            awb="DLV_STALE",
            operation_type="opt_out",
            status=OperationStatus.IN_PROGRESS.value,
            idempotency_key="prq-stale-001",
            request_fingerprint="3" * 64,
            request_payload={},
            attempt_count=1,
            started_at=now - timedelta(seconds=180),
        )
        op_unk = TmsOperation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ship_unk,
            awb="DLV_UNK",
            operation_type="reattempt",
            status=OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value,
            idempotency_key="prq-unk-001",
            request_fingerprint="4" * 64,
            request_payload={"date": "2026-12-25", "slot": "afternoon", "note": "recon"},
            attempt_count=1,
            last_error_code="IDEMPOTENCY_CONFLICT",
            audit_metadata={"last_http_status": 409},
            next_retry_at=now - timedelta(seconds=5),
        )
        session.add_all([op_pending, op_future, op_stale, op_unk])
        await session.commit()
        ids = (op_pending.id, op_future.id, op_stale.id, op_unk.id)

    # Mark DLV_STALE as already opted out externally on TMS so reconcile promotes without replay
    fake.shipments["DLV_STALE"]["opted_out"] = True
    fake.shipments["DLV_STALE"]["timeline"].append(
        {"at": now.isoformat(), "event": "CUSTOMER_OPTED_OUT", "detail": ""}
    )

    # Test #8 & #10: Discovery finds pending/stale/due-unknown in opt_out priority, skips future next_retry_at
    async with db_session_factory() as session:
        discovered = await discover_unfinished_operations(session, now=now)
        found_ids = [o.id for o in discovered]
        assert ids[0] in found_ids  # pending opt_out
        assert ids[2] in found_ids  # stale IN_PROGRESS opt_out
        assert ids[3] in found_ids  # due UNKNOWN
        assert ids[1] not in found_ids  # future next_retry_at skipped!
        assert set(found_ids[:2]) == {ids[0], ids[2]}  # opt_out prioritized first
        assert found_ids[2] == ids[3]  # non-opt-out comes after opt_out

    # Test #9: Fresh dispatcher instance ("after restart") dispatches & reconciles all due ops
    tenant_a = _make_tenant(TENANT_A_KEY)

    async def resolver(key_hash: str) -> TenantContext | None:
        return tenant_a if key_hash == TENANT_A_HASH else None

    client, hc = _make_tms_client(fake)
    dispatcher = TmsOperationDispatcher(
        session_factory=db_session_factory,
        tms_client=client,
        tenant_resolver=resolver,
        now_fn=lambda: now,
    )
    async with hc:
        res = await dispatcher.run_once()
        assert res.discovered == 3
        assert res.dispatched == 1
        assert res.reconciled == 2
        assert res.failed == 0

    async with db_session_factory() as session:
        p_after = await get_operation_by_id(session, tms_key_hash=TENANT_A_HASH, operation_id=ids[0])
        f_after = await get_operation_by_id(session, tms_key_hash=TENANT_A_HASH, operation_id=ids[1])
        s_after = await get_operation_by_id(session, tms_key_hash=TENANT_A_HASH, operation_id=ids[2])
        u_after = await get_operation_by_id(session, tms_key_hash=TENANT_A_HASH, operation_id=ids[3])
        assert p_after is not None and p_after.status == OperationStatus.SUCCEEDED.value
        assert p_after.idempotency_key == "prq-pend-001"
        assert f_after is not None and f_after.status == OperationStatus.PENDING.value
        assert s_after is not None and s_after.status == OperationStatus.SUCCEEDED.value
        assert s_after.reconciliation_outcome == "TIMELINE_MATCHED"
        # Ambiguous 409 unknown op was checked read-only (no duplicate POST replay!) and rescheduled
        assert u_after is not None and u_after.status == OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value
        assert u_after.next_retry_at is not None and u_after.next_retry_at > now

    assert not any(r["method"] == "POST" and r["path"] == "/v1/shipments/DLV_STALE/opt-out" for r in fake.request_log)
    assert not any(r["method"] == "POST" and r["path"] == "/v1/shipments/DLV_UNK/reattempt" for r in fake.request_log)
    post_pend = [r for r in fake.request_log if r["method"] == "POST" and r["path"] == "/v1/shipments/DLV_P/opt-out"]
    assert len(post_pend) == 1 and post_pend[0]["idempotency_key"] == "prq-pend-001"


async def test_dispatcher_bounded_auto_reconciliation_stops_unlimited_retries(
    db_session_factory,
) -> None:
    """Ambiguous 409 operations stop auto-polling after max_attempts."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    ship_id, _, _ = await _seed_shipment_ndr_conv(
        db_session_factory, fake, awb="DLV_CAP", ndr_id="NDR_CAP", with_conversation=False
    )
    now = datetime.now(timezone.utc)
    async with db_session_factory() as session:
        op = TmsOperation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ship_id,
            awb="DLV_CAP",
            operation_type="reattempt",
            status=OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value,
            idempotency_key="prq-cap-001",
            request_fingerprint="c" * 64,
            request_payload={"date": "2026-12-25", "slot": "morning", "note": "cap"},
            attempt_count=1,
            last_error_code="CONFLICT",
            audit_metadata={"last_http_status": 409},
            next_retry_at=now - timedelta(seconds=1),
        )
        session.add(op)
        await session.commit()
        op_id = op.id

    tenant_a = _make_tenant(TENANT_A_KEY)
    client, hc = _make_tms_client(fake)

    async def resolver(key_hash: str) -> TenantContext | None:
        return tenant_a if key_hash == TENANT_A_HASH else None

    current_time = now
    dispatcher = TmsOperationDispatcher(
        session_factory=db_session_factory,
        tms_client=client,
        tenant_resolver=resolver,
        max_attempts=2,
        now_fn=lambda: current_time,
    )
    async with hc:
        r1 = await dispatcher.run_once()
        assert r1.reconciled == 1
        current_time = current_time + timedelta(hours=1)
        r2 = await dispatcher.run_once()
        assert r2.reconciled == 1
        current_time = current_time + timedelta(hours=1)
        r3 = await dispatcher.run_once()
        assert r3.discovered == 0  # Auto-retry exhausted cleanly!

    async with db_session_factory() as session:
        final_op = await get_operation_by_id(session, tms_key_hash=TENANT_A_HASH, operation_id=op_id)
        assert final_op is not None
        assert final_op.audit_metadata.get("auto_retry_exhausted") is True
        assert final_op.next_retry_at is None


async def test_two_workers_competing_for_pending_and_stale_ops_single_winner(
    db_session_factory,
) -> None:
    """Tests #13 & #14: single-winner claim guarantees 1 TMS mutation and 1 reconciliation."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    ship_p, _, _ = await _seed_shipment_ndr_conv(
        db_session_factory, fake, awb="DLV_RACE_P", ndr_id="NDR_RACE_P", with_conversation=False
    )
    ship_s, _, _ = await _seed_shipment_ndr_conv(
        db_session_factory, fake, awb="DLV_RACE_S", ndr_id="NDR_RACE_S", with_conversation=False
    )
    now = datetime.now(timezone.utc)
    async with db_session_factory() as session:
        op_p = TmsOperation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ship_p,
            awb="DLV_RACE_P",
            operation_type="opt_out",
            status=OperationStatus.PENDING.value,
            idempotency_key="prq-race-p",
            request_fingerprint="a" * 64,
            request_payload={},
            attempt_count=0,
        )
        op_s = TmsOperation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ship_s,
            awb="DLV_RACE_S",
            operation_type="opt_out",
            status=OperationStatus.IN_PROGRESS.value,
            idempotency_key="prq-race-s",
            request_fingerprint="b" * 64,
            request_payload={},
            attempt_count=1,
            started_at=now - timedelta(minutes=5),
        )
        session.add_all([op_p, op_s])
        await session.commit()
        op_p_id, op_s_id = op_p.id, op_s.id

    fake.shipments["DLV_RACE_S"]["opted_out"] = True
    tenant_a = _make_tenant(TENANT_A_KEY)

    async def resolver(key_hash: str) -> TenantContext | None:
        return tenant_a if key_hash == TENANT_A_HASH else None

    client1, hc1 = _make_tms_client(fake)
    client2, hc2 = _make_tms_client(fake)
    w1 = TmsOperationDispatcher(session_factory=db_session_factory, tms_client=client1, tenant_resolver=resolver)
    w2 = TmsOperationDispatcher(session_factory=db_session_factory, tms_client=client2, tenant_resolver=resolver)

    async with hc1, hc2:
        p_outcomes = await asyncio.gather(
            w1.dispatch_operation(tms_key_hash=TENANT_A_HASH, operation_id=op_p_id),
            w2.dispatch_operation(tms_key_hash=TENANT_A_HASH, operation_id=op_p_id),
        )
        assert sorted(p_outcomes) == ["dispatched", "skipped"]
        assert len([r for r in fake.request_log if r["method"] == "POST" and r["path"] == "/v1/shipments/DLV_RACE_P/opt-out"]) == 1

        s_outcomes = await asyncio.gather(
            w1.dispatch_operation(tms_key_hash=TENANT_A_HASH, operation_id=op_s_id),
            w2.dispatch_operation(tms_key_hash=TENANT_A_HASH, operation_id=op_s_id),
        )
        assert sorted(s_outcomes) == ["reconciled", "skipped"]
        assert len([r for r in fake.request_log if r["method"] == "GET" and r["path"] == "/v1/shipments/DLV_RACE_S"]) == 1


# ----------------------------------------------------------------------
# PART C — Atomic Local-First Tx_STOP & Conversation Suppression (#16–#30)
# ----------------------------------------------------------------------


def test_detect_stop_command_strict_multilingual_matching() -> None:
    """Exact opt-out command detection avoids false positives like 'near bus stop'."""
    for phrase in ("STOP", "stop!", "  Stop. ", "unsubscribe", "band karo", "bhejna band karo", "बंद करो", "நிறுத்து"):
        assert detect_stop_command(phrase) is True
    for non_stop in ("near bus stop", "don't stop my parcel", "deliver tomorrow afternoon", "stop near gate 2"):
        assert detect_stop_command(non_stop) is False


async def test_tx_stop_atomicity_token_revocation_draft_clearing_and_single_confirmation(
    db_session_factory,
) -> None:
    """Tests #16, #17, #18, #19, #20, #21, #22."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    ship_id, _, conv_id = await _seed_shipment_ndr_conv(
        db_session_factory,
        fake,
        awb="DLV_STOP1",
        ndr_id="NDR_STOP1",
        with_pending_draft=True,
    )
    assert conv_id is not None
    conv_svc = ConversationService()

    # Simulate crash AFTER Tx_STOP commits, BEFORE external TMS dispatch (dispatch_tms=False)
    async with db_session_factory() as session:
        res = await conv_svc.handle_inbound_customer_message(
            session,
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv_id,
            content="STOP",
            idempotency_key="in-stop-1",
            dispatch_tms=False,
        )
    assert res.is_stop is True
    assert res.suppressed is True
    assert res.llm_allowed is False
    assert res.confirmation_created is True
    assert res.confirmation_message is not None
    assert res.confirmation_message.delivery_state == "persisted"
    assert res.confirmation_message.sender_role == "system"
    assert res.opt_out_operation_id is not None
    assert fake.request_log == []  # ZERO TMS HTTP calls before recovery!

    # Inspect committed DB state immediately after Tx_STOP
    async with db_session_factory() as session:
        conv = await session.get(Conversation, conv_id)
        ship = await session.get(Shipment, ship_id)
        op = await session.get(TmsOperation, res.opt_out_operation_id)
        opt_out = (
            await session.execute(
                select(CustomerOptOut).where(CustomerOptOut.tms_key_hash == TENANT_A_HASH)
            )
        ).scalar_one()

        assert ship is not None and ship.opted_out is True
        assert op is not None and op.operation_type == "opt_out" and op.status == OperationStatus.PENDING.value
        assert opt_out.tms_operation_id == op.id
        assert conv is not None
        assert conv.workflow_stage == "closed_opt_out"
        assert conv.status == "resolved"
        assert conv.resolved_at is not None
        assert conv.customer_token_hash is None
        assert conv.customer_token_expires_at is not None
        assert conv.pending_address_draft_ciphertext is None
        assert conv.pending_action_type is None
        assert conv.pending_action_fingerprint is None
        assert conv.pending_action_payload is None
        assert conv.pending_action_expires_at is None
        assert conv.reminder_due_at is None
        assert conv.next_reminder_at is None
        assert conv.processing_lease_id is None
        assert conv.processing_lease_expires_at is None
        assert conv.active_tms_operation_id == op.id
        assert conv.state_version == 1

    # Test #22: Restart discovers and dispatches the pending STOP operation
    tenant_a = _make_tenant(TENANT_A_KEY)

    async def resolver(key_hash: str) -> TenantContext | None:
        return tenant_a if key_hash == TENANT_A_HASH else None

    client, hc = _make_tms_client(fake)
    dispatcher = TmsOperationDispatcher(
        session_factory=db_session_factory,
        tms_client=client,
        tenant_resolver=resolver,
    )
    async with hc:
        cycle = await dispatcher.run_once()
        assert cycle.discovered == 1 and cycle.dispatched == 1

    async with db_session_factory() as session:
        op_after = await session.get(TmsOperation, res.opt_out_operation_id)
        assert op_after is not None and op_after.status == OperationStatus.SUCCEEDED.value
    assert fake.shipments["DLV_STOP1"]["opted_out"] is True


async def test_concurrent_and_repeated_stop_idempotent_single_tms_call_and_confirmation(
    db_session_factory,
) -> None:
    """Tests #23 & #24."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    _, _, conv_id = await _seed_shipment_ndr_conv(
        db_session_factory, fake, awb="DLV_STOP_RACE", ndr_id="NDR_STOP_RACE"
    )
    assert conv_id is not None
    tenant_a = _make_tenant(TENANT_A_KEY)
    client, hc = _make_tms_client(fake)
    conv_svc = ConversationService()

    async def _send_stop(idx: int):
        async with db_session_factory() as session:
            return await conv_svc.handle_inbound_customer_message(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                content="STOP",
                idempotency_key=f"stop-msg-{idx}",
                tms_client=client,
                tenant=tenant_a,
            )

    async with hc:
        r1, r2 = await asyncio.gather(_send_stop(1), _send_stop(2))
        r3 = await _send_stop(3)  # Repeated STOP afterwards

    assert r1.opt_out_operation_id == r2.opt_out_operation_id == r3.opt_out_operation_id
    assert sum(1 for r in (r1, r2, r3) if r.confirmation_created) == 1
    post_calls = [r for r in fake.request_log if r["method"] == "POST" and r["path"] == "/v1/shipments/DLV_STOP_RACE/opt-out"]
    assert len(post_calls) == 1

    async with db_session_factory() as session:
        op_count = (await session.execute(select(func.count()).select_from(TmsOperation))).scalar_one()
        opt_count = (await session.execute(select(func.count()).select_from(CustomerOptOut))).scalar_one()
        conf_count = (
            await session.execute(
                select(func.count())
                .select_from(ConversationMessage)
                .where(
                    ConversationMessage.conversation_id == conv_id,
                    ConversationMessage.sender_role == "system",
                )
            )
        ).scalar_one()
        assert op_count == 1
        assert opt_count == 1
        assert conf_count == 1


async def test_stop_survives_tms_500_422_timeout_and_monotonic_ndr_refresh(
    db_session_factory,
) -> None:
    """Tests #25, #26, #27."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    ship_1, _, conv_1 = await _seed_shipment_ndr_conv(
        db_session_factory, fake, awb="DLV_S500", ndr_id="NDR_S500"
    )
    ship_2, _, conv_2 = await _seed_shipment_ndr_conv(
        db_session_factory, fake, awb="DLV_S422", ndr_id="NDR_S422"
    )
    assert conv_1 is not None and conv_2 is not None
    tenant_a = _make_tenant(TENANT_A_KEY)
    client, hc = _make_tms_client(fake, max_retries=1)
    conv_svc = ConversationService()

    for _ in range(2):
        fake.enqueue_fault("POST", "/v1/shipments/DLV_S500/opt-out", FaultAction(status_code=500))
    fake.enqueue_fault(
        "POST",
        "/v1/shipments/DLV_S422/opt-out",
        FaultAction(status_code=422, body={"error": {"code": "UNKNOWN_OPT_ERR", "message": "Err"}}),
    )

    async with hc:
        async with db_session_factory() as session:
            res_500 = await conv_svc.handle_inbound_customer_message(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_1,
                content="STOP",
                tms_client=client,
                tenant=tenant_a,
            )
        async with db_session_factory() as session:
            res_422 = await conv_svc.handle_inbound_customer_message(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_2,
                content="STOP",
                tms_client=client,
                tenant=tenant_a,
            )

    # Undocumented opt-out 422 AND exhausted 500 settle UNKNOWN_PENDING_RECONCILIATION, NEVER undo local STOP
    async with db_session_factory() as session:
        op_500 = await session.get(TmsOperation, res_500.opt_out_operation_id)
        op_422 = await session.get(TmsOperation, res_422.opt_out_operation_id)
        s1 = await session.get(Shipment, ship_1)
        s2 = await session.get(Shipment, ship_2)
        assert op_500 is not None and op_500.status == OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value
        assert op_422 is not None and op_422.status == OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value
        assert s1 is not None and s1.opted_out is True
        assert s2 is not None and s2.opted_out is True

        # Test #27: NDR refresh returning opted_out=False cannot undo local suppression
        ndr_item = NdrEventItem.model_validate(fake.ndrs[0])
        detail_false = ShipmentDetail.model_validate({**fake.shipments["DLV_S500"], "opted_out": False})
        await upsert_ndr_batch(
            session,
            tms_key_hash=TENANT_A_HASH,
            items=[ndr_item],
            source="polling",
            shipments_by_awb={"DLV_S500": detail_false},
        )
        await session.commit()
        session.expire_all()
        s1_after = await session.get(Shipment, ship_1)
        assert s1_after is not None and s1_after.opted_out is True


async def test_cross_shipment_suppression_no_llm_and_human_takeover_preserved(
    db_session_factory,
) -> None:
    """Tests #28, #29, #30."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    shared_phone_hash = hash_api_key("9199998888")
    _, _, conv_1 = await _seed_shipment_ndr_conv(
        db_session_factory,
        fake,
        awb="DLV_X1",
        ndr_id="NDR_X1",
        phone_hash=shared_phone_hash,
    )
    _, _, conv_2 = await _seed_shipment_ndr_conv(
        db_session_factory,
        fake,
        awb="DLV_X2",
        ndr_id="NDR_X2",
        phone_hash=shared_phone_hash,
    )
    _, _, conv_takeover = await _seed_shipment_ndr_conv(
        db_session_factory,
        fake,
        awb="DLV_TK1",
        ndr_id="NDR_TK1",
        phone_hash=hash_api_key("9177776666"),
    )
    assert conv_1 is not None and conv_2 is not None and conv_takeover is not None
    conv_svc = ConversationService()
    tenant_a = _make_tenant(TENANT_A_KEY)
    client, hc = _make_tms_client(fake)

    async with hc:
        # Opt out on conv_1 (DLV_X1)
        async with db_session_factory() as session:
            await conv_svc.handle_inbound_customer_message(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_1,
                content="STOP",
                tms_client=client,
                tenant=tenant_a,
            )

        # Test #28 & #29: Inbound message on conv_2 (DLV_X2, same phone_hash) is suppressed, zero LLM/reply
        async with db_session_factory() as session:
            sup_res = await conv_svc.handle_inbound_customer_message(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_2,
                content="Please deliver tomorrow morning",
                tms_client=client,
                tenant=tenant_a,
            )
            assert sup_res.suppressed is True
            assert sup_res.is_stop is False
            assert sup_res.llm_allowed is False
            assert sup_res.confirmation_message is None
            assert "DLV_X2" not in sup_res.message.content

            # Direct assistant reply on conv_2 is also blocked by opt-out suppression
            with pytest.raises(InvalidConversationTransitionError, match="opted out"):
                await conv_svc.persist_assistant_message(
                    session,
                    tms_key_hash=TENANT_A_HASH,
                    conversation_id=conv_2,
                    content="Should never be sent",
                )

        # Test #30: Operator takeover preserved when customer sends STOP
        async with db_session_factory() as session:
            await conv_svc.take_over_conversation(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_takeover,
                assigned_operator="Shift Lead",
            )
        async with db_session_factory() as session:
            tk_stop = await conv_svc.handle_inbound_customer_message(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_takeover,
                content="STOP",
                tms_client=client,
                tenant=tenant_a,
            )
            assert tk_stop.is_stop is True
            assert tk_stop.suppressed is True
            assert tk_stop.llm_allowed is False
            assert tk_stop.confirmation_created is True
            assert tk_stop.confirmation_message is not None
            assert tk_stop.confirmation_message.sender_role == "system"

        async with db_session_factory() as session:
            tk_conv = await session.get(Conversation, conv_takeover)
            assert tk_conv is not None
            assert tk_conv.human_takeover is True
            assert tk_conv.assigned_operator == "Shift Lead"
            assert tk_conv.taken_over_at is not None
            assert tk_conv.workflow_stage == "closed_opt_out"
            assert tk_conv.status == "resolved"
