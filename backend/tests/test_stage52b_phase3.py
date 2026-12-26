"""Stage 5.2B Phase 3 concurrency, lease-fencing & execution-safety test suite.

Runs strictly offline against FakeDelliveryTMSTransport and isolated PostgreSQL
test database (`parcelresq_test`). Covers all 12 required Phase 3 scenarios:
1. Concurrent inbound message lease contention.
2. Lease acquisition, contention, takeover/resolved/cross-tenant rejection.
3. Lease expiry and safe reacquisition with monotonic lease_generation.
4. Stale fencing token rejection across renew, fenced update, message commit,
   execution claim, Tx3, and safe release (plus protected-field guard).
5. LeaseHeartbeat renewal during long-running work and loss detection.
6. Duplicate/concurrent confirmation submission producing strictly 1 TMS write.
7. Confirmation replay rejected after state/version/fingerprint/expiry changes.
8. Operator takeover BEFORE Tx2 (0 TMS calls) and AFTER Tx2 (TmsOperation
   persisted honestly, Tx3 fenced, takeover metadata untouched).
9. STOP arriving during active processing (preempts lease, fences worker,
   keeps cross-shipment suppression & TMS failure immunity).
10. Ambiguous TMS outcome routes to awaiting_reconciliation (never false success).
11. Deadlock-sensitive concurrent mix (Tx_STOP + Tx2 + takeover + finalize).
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
from pydantic import SecretStr, ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url

from app.core.config import Settings
from app.core.database import create_engine_and_sessionmaker
from app.features.conversations.exceptions import (
    ConfirmationRejectedError,
    ConversationLeaseConflictError,
    ConversationNotFoundError,
    ConversationValidationError,
    InvalidConversationTransitionError,
    StaleLeaseError,
)
from app.features.conversations.leases import LeaseHeartbeat
from app.features.conversations.models import Conversation
from app.features.conversations.schemas import PendingActionConfirmationRequest
from app.features.conversations.service import (
    ConversationService,
    compute_pending_action_fingerprint,
)
from app.features.ndr.models import NdrCase, Shipment
from app.features.recovery.dispatcher import TmsOperationDispatcher
from app.features.recovery.models import CustomerOptOut, TmsOperation
from app.features.recovery.service import RecoveryService
from app.features.recovery.state_machine import OperationStatus
from app.integrations.dellivery_tms import (
    DelliveryTMSClient,
    PerKeyRateLimiterRegistry,
    ReattemptRequest,
    TMSOperationResult,
)
from app.shared.dependencies import TenantContext
from app.shared.enums import OperationOutcomeState
from app.shared.security import hash_api_key, mask_api_key
from tests.fakes.fake_tms import FakeDelliveryTMSTransport, FaultAction

BACKEND_DIR = Path(__file__).resolve().parents[1]
TENANT_A_KEY = "tms_phase3_tenant_a_0001"
TENANT_B_KEY = "tms_phase3_tenant_b_0002"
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
def phase3_migrated_db_url() -> str:
    test_url = _build_test_db_url()
    asyncio.run(_ensure_test_database(test_url))
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", test_url)
    alembic_command.upgrade(cfg, "head")
    return test_url


@pytest.fixture()
async def db_session_factory(phase3_migrated_db_url: str):
    engine, session_factory = create_engine_and_sessionmaker(phase3_migrated_db_url)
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


async def _seed_pending_conv(
    session_factory,
    fake_tms: FakeDelliveryTMSTransport,
    *,
    api_key: str = TENANT_A_KEY,
    awb: str,
    ndr_id: str,
    phone_hash: str | None = None,
    workflow_stage: str = "awaiting_confirmation",
    pending_action_type: str | None = "reattempt",
    pending_action_version: int = 1,
    pending_action_payload: dict[str, object] | None = None,
    pending_action_fingerprint: str | None = None,
    pending_action_expires_at: datetime | None = None,
    payment_mode: str = "COD",
    with_draft_and_token: bool = True,
) -> tuple[UUID, UUID, UUID, str]:
    tms_key_hash = hash_api_key(api_key)
    fake_tms.seed_ndr(
        ndr_id=ndr_id,
        awb=awb,
        reason_code="CUSTOMER_NOT_REACHABLE",
        payment_mode=payment_mode,
        city="Bengaluru",
        pincode="560038",
    )
    now = datetime.now(timezone.utc)
    expires = pending_action_expires_at or (now + timedelta(minutes=20))
    resolved_phone = phone_hash or hash_api_key(f"phone_{awb}_{tms_key_hash[:6]}")
    payload = (
        dict(pending_action_payload)
        if pending_action_payload is not None
        else (
            {"date": "2026-12-25", "slot": "afternoon", "note": "confirmed"}
            if pending_action_type
            else None
        )
    )

    async with session_factory() as session:
        ship = Shipment(
            tms_key_hash=tms_key_hash,
            awb=awb,
            brand="TestBrand",
            delivery_status="NDR",
            payment_mode=payment_mode,
            cod_amount=650,
            customer_display_name="T*** C***",
            customer_phone_hash=resolved_phone,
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
            attempted_at=now,
            preferred_language="en",
            ndr_status="open",
            ingestion_source="polling",
        )
        session.add(ndr)
        await session.flush()

        fp = (
            pending_action_fingerprint
            if pending_action_fingerprint is not None
            else (
                compute_pending_action_fingerprint(
                    pending_action_type, awb, ndr.id, payload
                )
                if pending_action_type and payload is not None
                else ""
            )
        )

        conv = Conversation(
            tms_key_hash=tms_key_hash,
            shipment_id=ship.id,
            ndr_case_id=ndr.id,
            awb=awb,
            preferred_language="en",
            status="awaiting_customer",
            workflow_stage=workflow_stage,
            pending_action_type=pending_action_type,
            pending_action_version=pending_action_version,
            pending_action_fingerprint=fp if pending_action_type and fp else None,
            pending_action_payload=payload if pending_action_type else None,
            pending_action_expires_at=expires if pending_action_type else None,
            pending_address_draft_ciphertext="v1:encrypted_draft" if with_draft_and_token else None,
            customer_token_hash=hash_api_key(f"tok_{awb}") if with_draft_and_token else None,
            customer_token_expires_at=(now + timedelta(hours=24)) if with_draft_and_token else None,
            reminder_due_at=(now + timedelta(hours=2)) if with_draft_and_token else None,
            next_reminder_at=(now + timedelta(hours=2)) if with_draft_and_token else None,
        )
        session.add(conv)
        await session.commit()
        return ship.id, ndr.id, conv.id, fp


# ----------------------------------------------------------------------
# Tests #1, #2, #3: Lease Acquisition, Contention, Expiry & Reacquisition
# ----------------------------------------------------------------------


async def test_concurrent_lease_acquisition_contention_and_tenant_isolation(
    db_session_factory,
) -> None:
    """Tests #1 & #2: two concurrent workers race for one conversation; strictly 1 wins."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    _, _, conv_id, _ = await _seed_pending_conv(
        db_session_factory, fake, awb="DLV_P3_L1", ndr_id="NDR_P3_L1"
    )
    svc = ConversationService()

    async def _try_acquire():
        async with db_session_factory() as session:
            try:
                return await svc.acquire_processing_lease(
                    session, tms_key_hash=TENANT_A_HASH, conversation_id=conv_id
                )
            except ConversationLeaseConflictError:
                return None

    r1, r2 = await asyncio.gather(_try_acquire(), _try_acquire())
    winners = [r for r in (r1, r2) if r is not None]
    assert len(winners) == 1
    winner = winners[0]
    assert winner.lease_generation == 1

    # Cross-tenant lease acquisition rejected with ConversationNotFoundError
    async with db_session_factory() as session:
        with pytest.raises(ConversationNotFoundError):
            await svc.acquire_processing_lease(
                session, tms_key_hash=TENANT_B_HASH, conversation_id=conv_id
            )


async def test_lease_expiry_reacquisition_and_stale_fencing_protection(
    db_session_factory,
) -> None:
    """Tests #3 & #4: expired lease is reacquired with higher gen; stale worker fenced everywhere."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    _, _, conv_id, fp = await _seed_pending_conv(
        db_session_factory, fake, awb="DLV_P3_EXP", ndr_id="NDR_P3_EXP"
    )
    base_time = datetime(2026, 12, 26, 6, 0, tzinfo=timezone.utc)
    now_ref = {"t": base_time}
    svc = ConversationService(now_fn=lambda: now_ref["t"])

    # Worker 1 acquires lease (gen=1, expires at +45s)
    async with db_session_factory() as session:
        w1 = await svc.acquire_processing_lease(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv_id, ttl_seconds=45
        )
    assert w1.lease_generation == 1

    # Before expiry, Worker 2 is blocked
    now_ref["t"] = base_time + timedelta(seconds=30)
    async with db_session_factory() as session:
        with pytest.raises(ConversationLeaseConflictError):
            await svc.acquire_processing_lease(
                session, tms_key_hash=TENANT_A_HASH, conversation_id=conv_id
            )

    # After expiry (+46s), Worker 2 reacquires cleanly (gen=2)
    now_ref["t"] = base_time + timedelta(seconds=46)
    async with db_session_factory() as session:
        w2 = await svc.acquire_processing_lease(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv_id, ttl_seconds=45
        )
    assert w2.lease_generation == 2
    assert w2.lease_id != w1.lease_id

    # Stale Worker 1 is fenced out of renew, fenced update, message commit, execution claim, AND release
    async with db_session_factory() as session:
        with pytest.raises(StaleLeaseError):
            await svc.renew_processing_lease(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                lease_id=w1.lease_id,
                lease_generation=w1.lease_generation,
            )
    async with db_session_factory() as session:
        with pytest.raises(StaleLeaseError):
            await svc.apply_fenced_state_update(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                lease_id=w1.lease_id,
                lease_generation=w1.lease_generation,
                updates={"handoff_reason": "stale_worker_overwrite"},
            )
    async with db_session_factory() as session:
        with pytest.raises(StaleLeaseError):
            await svc.handle_inbound_customer_message(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                content="late turn",
                lease_id=w1.lease_id,
                lease_generation=w1.lease_generation,
            )
    async with db_session_factory() as session:
        with pytest.raises(StaleLeaseError):
            await svc.claim_pending_action_execution(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                lease_id=w1.lease_id,
                lease_generation=w1.lease_generation,
                confirmation=PendingActionConfirmationRequest(
                    action_type="reattempt",
                    expected_action_version=1,
                    expected_action_fingerprint=fp,
                    expected_state_version=0,
                    canonical_payload={"date": "2026-12-25", "slot": "afternoon", "note": "confirmed"},
                ),
            )

    # Releasing with Worker 1's stale token MUST NOT clear Worker 2's active lease
    async with db_session_factory() as session:
        released_w1 = await svc.release_processing_lease(
            session,
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv_id,
            lease_id=w1.lease_id,
            lease_generation=w1.lease_generation,
        )
        assert released_w1 is False
        conv = await session.get(Conversation, conv_id)
        assert conv is not None
        assert conv.processing_lease_id == w2.lease_id
        assert conv.lease_generation == 2

    # Fenced update explicitly refuses protected operator takeover fields
    async with db_session_factory() as session:
        with pytest.raises(ConversationValidationError, match="protected fields"):
            await svc.apply_fenced_state_update(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                lease_id=w2.lease_id,
                lease_generation=w2.lease_generation,
                updates={"human_takeover": False},
            )

    # Releasing with Worker 2's valid token succeeds cleanly
    async with db_session_factory() as session:
        released_w2 = await svc.release_processing_lease(
            session,
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv_id,
            lease_id=w2.lease_id,
            lease_generation=w2.lease_generation,
        )
        assert released_w2 is True


# ----------------------------------------------------------------------
# Test #5: Lease Heartbeat Renewal & Loss Detection
# ----------------------------------------------------------------------


async def test_lease_heartbeat_renews_and_detects_revocation(
    db_session_factory,
) -> None:
    """Test #5: LeaseHeartbeat extends expiry while valid and flips is_lost on takeover."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    _, _, conv_id, _ = await _seed_pending_conv(
        db_session_factory, fake, awb="DLV_P3_HB", ndr_id="NDR_P3_HB"
    )
    svc = ConversationService()

    async with db_session_factory() as session:
        lease = await svc.acquire_processing_lease(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv_id, ttl_seconds=2.0
        )

    async with LeaseHeartbeat(
        session_factory=db_session_factory,
        tms_key_hash=TENANT_A_HASH,
        lease=lease,
        ttl_seconds=2.0,
        heartbeat_seconds=0.05,
    ) as hb:
        for _ in range(25):
            if hb.renewals_succeeded >= 2:
                break
            await asyncio.sleep(0.04)
        assert hb.renewals_succeeded >= 2
        assert hb.is_lost is False
        hb.assert_valid()

        # Operator takeover revokes the lease while heartbeat is active
        async with db_session_factory() as session:
            await svc.take_over_conversation(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                assigned_operator="Ops Lead",
            )
        for _ in range(25):
            if hb.is_lost:
                break
            await asyncio.sleep(0.04)
        assert hb.is_lost is True
        with pytest.raises(StaleLeaseError):
            hb.assert_valid()


# ----------------------------------------------------------------------
# Tests #6 & #7: Confirmation Safety, Duplicate & Replay Rejection
# ----------------------------------------------------------------------


async def test_duplicate_and_stale_confirmations_rejected_safely(
    db_session_factory,
) -> None:
    """Tests #6 & #7: duplicate/concurrent confirmations issue 1 TMS write; replays fail."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    _, _, conv_id, fp = await _seed_pending_conv(
        db_session_factory, fake, awb="DLV_P3_CONF", ndr_id="NDR_P3_CONF"
    )
    tenant_a = _make_tenant(TENANT_A_KEY)
    client, hc = _make_tms_client(fake)
    svc = ConversationService()

    async with db_session_factory() as session:
        lease = await svc.acquire_processing_lease(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv_id
        )

    bad_requests = [
        # Wrong action type
        PendingActionConfirmationRequest(
            action_type="rto",
            expected_action_version=1,
            expected_action_fingerprint=fp,
            expected_state_version=0,
            canonical_payload={"reason": "wrong"},
        ),
        # Stale pending_action_version
        PendingActionConfirmationRequest(
            action_type="reattempt",
            expected_action_version=0,
            expected_action_fingerprint=fp,
            expected_state_version=0,
            canonical_payload={"date": "2026-12-25", "slot": "afternoon", "note": "confirmed"},
        ),
        # Mismatched fingerprint
        PendingActionConfirmationRequest(
            action_type="reattempt",
            expected_action_version=1,
            expected_action_fingerprint="b" * 64,
            expected_state_version=0,
            canonical_payload={"date": "2026-12-25", "slot": "afternoon", "note": "confirmed"},
        ),
        # Mismatched state_version
        PendingActionConfirmationRequest(
            action_type="reattempt",
            expected_action_version=1,
            expected_action_fingerprint=fp,
            expected_state_version=99,
            canonical_payload={"date": "2026-12-25", "slot": "afternoon", "note": "confirmed"},
        ),
        # Altered payload with valid stored fingerprint
        PendingActionConfirmationRequest(
            action_type="reattempt",
            expected_action_version=1,
            expected_action_fingerprint=fp,
            expected_state_version=0,
            canonical_payload={"date": "2026-12-28", "slot": "afternoon", "note": "confirmed"},
        ),
        # Extra field injected into payload with valid stored fingerprint
        PendingActionConfirmationRequest(
            action_type="reattempt",
            expected_action_version=1,
            expected_action_fingerprint=fp,
            expected_state_version=0,
            canonical_payload={"date": "2026-12-25", "slot": "afternoon", "note": "confirmed", "extra": "tamper"},
        ),
    ]
    for bad in bad_requests:
        async with db_session_factory() as session:
            with pytest.raises(ConfirmationRejectedError):
                await svc.claim_pending_action_execution(
                    session,
                    tms_key_hash=TENANT_A_HASH,
                    conversation_id=conv_id,
                    lease_id=lease.lease_id,
                    lease_generation=lease.lease_generation,
                    confirmation=bad,
                )

    # Expired pending_action_expires_at rejected cleanly
    async with db_session_factory() as session:
        await session.execute(
            text(
                "UPDATE conversations SET pending_action_expires_at = :past WHERE id = :cid"
            ),
            {"past": datetime.now(timezone.utc) - timedelta(seconds=1), "cid": conv_id},
        )
        await session.commit()
    valid_conf = PendingActionConfirmationRequest(
        action_type="reattempt",
        expected_action_version=1,
        expected_action_fingerprint=fp,
        expected_state_version=0,
        canonical_payload={"date": "2026-12-25", "slot": "afternoon", "note": "confirmed"},
    )
    async with db_session_factory() as session:
        with pytest.raises(ConfirmationRejectedError, match="expired"):
            await svc.claim_pending_action_execution(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                lease_id=lease.lease_id,
                lease_generation=lease.lease_generation,
                confirmation=valid_conf,
            )

    # Restore future expiry; two concurrent confirmation executions -> strictly 1 TMS POST
    async with db_session_factory() as session:
        await session.execute(
            text(
                "UPDATE conversations SET pending_action_expires_at = :fut WHERE id = :cid"
            ),
            {"fut": datetime.now(timezone.utc) + timedelta(minutes=10), "cid": conv_id},
        )
        await session.commit()

    async def _confirm_once():
        async with db_session_factory() as session:
            try:
                return await svc.execute_confirmed_pending_action(
                    session,
                    tenant=tenant_a,
                    conversation_id=conv_id,
                    lease_id=lease.lease_id,
                    lease_generation=lease.lease_generation,
                    confirmation=valid_conf,
                    tms_client=client,
                    release_lease=False,
                )
            except (ConfirmationRejectedError, StaleLeaseError):
                return None

    async with hc:
        r1, r2 = await asyncio.gather(_confirm_once(), _confirm_once())
        winners = [r for r in (r1, r2) if r is not None]
        assert len(winners) == 1
        assert winners[0].operation_status == OperationStatus.SUCCEEDED.value
        assert winners[0].conversation_updated is True
        assert winners[0].fenced is False

        # Replaying confirmation after completion is rejected cleanly
        async with db_session_factory() as session:
            with pytest.raises(ConfirmationRejectedError):
                await svc.execute_confirmed_pending_action(
                    session,
                    tenant=tenant_a,
                    conversation_id=conv_id,
                    lease_id=lease.lease_id,
                    lease_generation=lease.lease_generation,
                    confirmation=valid_conf,
                    tms_client=client,
                )

    post_calls = [r for r in fake.request_log if r["method"] == "POST"]
    assert len(post_calls) == 1
    async with db_session_factory() as session:
        conv_after = await session.get(Conversation, conv_id)
        assert conv_after is not None
        assert conv_after.workflow_stage == "completed_recovery"
        assert conv_after.pending_address_draft_ciphertext is None


# ----------------------------------------------------------------------
# Test #8: Operator Takeover Before vs After Tx2 Execution Claim
# ----------------------------------------------------------------------


async def test_operator_takeover_before_and_after_execution_claim(
    db_session_factory,
) -> None:
    """Test #8: pre-Tx2 takeover yields 0 TMS calls; post-Tx2 takeover fences Tx3 cleanly."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    _, _, conv_pre, fp_pre = await _seed_pending_conv(
        db_session_factory, fake, awb="DLV_P3_TKPRE", ndr_id="NDR_P3_TKPRE"
    )
    _, _, conv_post, fp_post = await _seed_pending_conv(
        db_session_factory, fake, awb="DLV_P3_TKPOST", ndr_id="NDR_P3_TKPOST"
    )
    tenant_a = _make_tenant(TENANT_A_KEY)
    client, hc = _make_tms_client(fake)
    svc = ConversationService()

    # Case A: Takeover wins BEFORE Tx2 -> drafts/tokens wiped, Worker 1 fenced, 0 TMS calls
    async with db_session_factory() as session:
        l_pre = await svc.acquire_processing_lease(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv_pre
        )
    async with db_session_factory() as session:
        await svc.take_over_conversation(
            session,
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv_pre,
            assigned_operator="Lead Fatima",
        )
    async with db_session_factory() as session:
        c_pre = await session.get(Conversation, conv_pre)
        assert c_pre is not None
        assert c_pre.human_takeover is True
        assert c_pre.assigned_operator == "Lead Fatima"
        assert c_pre.taken_over_at is not None
        assert c_pre.customer_token_hash is None
        assert c_pre.pending_address_draft_ciphertext is None
        assert c_pre.pending_action_type is None
        assert c_pre.processing_lease_id is None
        assert c_pre.lease_generation == l_pre.lease_generation + 1
        assert c_pre.workflow_stage == "escalated"

    async with hc:
        async with db_session_factory() as session:
            with pytest.raises(StaleLeaseError):
                await svc.execute_confirmed_pending_action(
                    session,
                    tenant=tenant_a,
                    conversation_id=conv_pre,
                    lease_id=l_pre.lease_id,
                    lease_generation=l_pre.lease_generation,
                    confirmation=PendingActionConfirmationRequest(
                        action_type="reattempt",
                        expected_action_version=1,
                        expected_action_fingerprint=fp_pre,
                        expected_state_version=1,
                        canonical_payload={"date": "2026-12-25", "slot": "afternoon", "note": "confirmed"},
                    ),
                    tms_client=client,
                )
        assert not any(r["path"] == "/v1/shipments/DLV_P3_TKPRE/reattempt" for r in fake.request_log)

        # Case B: Takeover happens AFTER Tx2 while TMS POST is in flight -> TmsOperation persists
        # honestly as SUCCEEDED (never CANCELLED!), Tx3 is fenced, takeover fields preserved!
        async with db_session_factory() as session:
            l_post = await svc.acquire_processing_lease(
                session, tms_key_hash=TENANT_A_HASH, conversation_id=conv_post
            )

        async def _slow_tms_call(claim):
            # Simulate operator takeover committing while HTTP request is in flight
            async with db_session_factory() as tk_session:
                await svc.take_over_conversation(
                    tk_session,
                    tms_key_hash=TENANT_A_HASH,
                    conversation_id=conv_post,
                    assigned_operator="Lead Ritu",
                )
            return await client.schedule_reattempt(
                claim.awb,
                ReattemptRequest.model_validate(claim.canonical_payload),
                idempotency_key=claim.idempotency_key,
                api_key=tenant_a.raw_api_key,
            )

        async with db_session_factory() as session:
            exec_res = await svc.execute_confirmed_pending_action(
                session,
                tenant=tenant_a,
                conversation_id=conv_post,
                lease_id=l_post.lease_id,
                lease_generation=l_post.lease_generation,
                confirmation=PendingActionConfirmationRequest(
                    action_type="reattempt",
                    expected_action_version=1,
                    expected_action_fingerprint=fp_post,
                    expected_state_version=0,
                    canonical_payload={"date": "2026-12-25", "slot": "afternoon", "note": "confirmed"},
                ),
                tms_client=client,
                tms_call=_slow_tms_call,
            )

    assert exec_res.operation_status == OperationStatus.SUCCEEDED.value
    assert exec_res.fenced is True
    assert exec_res.conversation_updated is False

    async with db_session_factory() as session:
        c_post = await session.get(Conversation, conv_post)
        op_post = await session.get(TmsOperation, exec_res.operation_id)
        assert op_post is not None and op_post.status == OperationStatus.SUCCEEDED.value
        assert c_post is not None
        assert c_post.human_takeover is True
        assert c_post.assigned_operator == "Lead Ritu"
        assert c_post.taken_over_at is not None
        # Keeps executing stage so operator sees the in-flight op honestly (not overwritten to completed_recovery)
        assert c_post.workflow_stage == "executing"
        assert c_post.active_tms_operation_id == op_post.id


# ----------------------------------------------------------------------
# Tests #9 & #10: STOP Preemption + Ambiguous TMS Outcome Safety
# ----------------------------------------------------------------------


async def test_stop_preempts_active_lease_and_preserves_suppression_on_tms_failure(
    db_session_factory,
) -> None:
    """Test #9: STOP preempts active worker lease, fences Tx2, keeps suppression on TMS 500."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    shared_phone = hash_api_key("9188887777")
    ship1, _, conv1, fp1 = await _seed_pending_conv(
        db_session_factory,
        fake,
        awb="DLV_P3_S1",
        ndr_id="NDR_P3_S1",
        phone_hash=shared_phone,
    )
    _, _, conv2, fp2 = await _seed_pending_conv(
        db_session_factory,
        fake,
        awb="DLV_P3_S2",
        ndr_id="NDR_P3_S2",
        phone_hash=shared_phone,
    )
    tenant_a = _make_tenant(TENANT_A_KEY)
    client, hc = _make_tms_client(fake, max_retries=1)
    svc = ConversationService()

    # Worker 1 holds active lease on conv1 and conv2
    async with db_session_factory() as session:
        l1 = await svc.acquire_processing_lease(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv1
        )
    async with db_session_factory() as session:
        l2 = await svc.acquire_processing_lease(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv2
        )

    # TMS fails opt-out with 500s
    for _ in range(2):
        fake.enqueue_fault("POST", "/v1/shipments/DLV_P3_S1/opt-out", FaultAction(status_code=500))

    async with hc:
        async with db_session_factory() as session:
            stop_res = await svc.handle_inbound_customer_message(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv1,
                content="STOP",
                tms_client=client,
                tenant=tenant_a,
            )
        assert stop_res.is_stop is True
        assert stop_res.suppressed is True

        # Active Worker 1 on conv1 is fenced out (lease_generation incremented by STOP)
        async with db_session_factory() as session:
            with pytest.raises(StaleLeaseError):
                await svc.execute_confirmed_pending_action(
                    session,
                    tenant=tenant_a,
                    conversation_id=conv1,
                    lease_id=l1.lease_id,
                    lease_generation=l1.lease_generation,
                    confirmation=PendingActionConfirmationRequest(
                        action_type="reattempt",
                        expected_action_version=1,
                        expected_action_fingerprint=fp1,
                        expected_state_version=0,
                        canonical_payload={"date": "2026-12-25", "slot": "afternoon", "note": "confirmed"},
                    ),
                    tms_client=client,
                )

        # Cross-shipment worker on conv2 (same phone_hash) is blocked from recovery execution
        async with db_session_factory() as session:
            with pytest.raises(ConfirmationRejectedError, match="opted out"):
                await svc.claim_pending_action_execution(
                    session,
                    tms_key_hash=TENANT_A_HASH,
                    conversation_id=conv2,
                    lease_id=l2.lease_id,
                    lease_generation=l2.lease_generation,
                    confirmation=PendingActionConfirmationRequest(
                        action_type="reattempt",
                        expected_action_version=1,
                        expected_action_fingerprint=fp2,
                        expected_state_version=0,
                        canonical_payload={"date": "2026-12-25", "slot": "afternoon", "note": "confirmed"},
                    ),
                )

    assert not any(r["path"].endswith("/reattempt") for r in fake.request_log)
    async with db_session_factory() as session:
        s1 = await session.get(Shipment, ship1)
        c1 = await session.get(Conversation, conv1)
        op1 = await session.get(TmsOperation, stop_res.opt_out_operation_id)
        assert s1 is not None and s1.opted_out is True
        assert c1 is not None and c1.workflow_stage == "closed_opt_out"
        assert c1.lease_generation > l1.lease_generation
        assert op1 is not None and op1.status == OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value


async def test_ambiguous_tms_outcome_moves_to_awaiting_reconciliation_not_success(
    db_session_factory,
) -> None:
    """Ambiguous TMS response leaves conversation in awaiting_reconciliation (never false success)."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    _, _, conv_id, fp = await _seed_pending_conv(
        db_session_factory, fake, awb="DLV_P3_AMB", ndr_id="NDR_P3_AMB"
    )
    tenant_a = _make_tenant(TENANT_A_KEY)
    client, hc = _make_tms_client(fake, max_retries=0)
    svc = ConversationService()

    fake.enqueue_fault(
        "POST",
        "/v1/shipments/DLV_P3_AMB/reattempt",
        FaultAction(status_code=409, body={"error": {"code": "CONFLICT", "message": "In flight"}}),
    )

    async with db_session_factory() as session:
        lease = await svc.acquire_processing_lease(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv_id
        )

    async with hc, db_session_factory() as session:
        res = await svc.execute_confirmed_pending_action(
            session,
            tenant=tenant_a,
            conversation_id=conv_id,
            lease_id=lease.lease_id,
            lease_generation=lease.lease_generation,
            confirmation=PendingActionConfirmationRequest(
                action_type="reattempt",
                expected_action_version=1,
                expected_action_fingerprint=fp,
                expected_state_version=0,
                canonical_payload={"date": "2026-12-25", "slot": "afternoon", "note": "confirmed"},
            ),
            tms_client=client,
        )

    assert res.operation_status == OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value
    async with db_session_factory() as session:
        conv = await session.get(Conversation, conv_id)
        assert conv is not None
        assert conv.workflow_stage == "awaiting_reconciliation"


# ----------------------------------------------------------------------
# Test #11: Deadlock-Sensitive Concurrent Mix
# ----------------------------------------------------------------------


async def test_concurrent_stop_takeover_and_execution_claim_deadlock_free(
    db_session_factory,
) -> None:
    """Test #11: racing Tx_STOP, Tx2 execution claim, and takeover never deadlock."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    _, _, conv_id, fp = await _seed_pending_conv(
        db_session_factory, fake, awb="DLV_P3_DL", ndr_id="NDR_P3_DL"
    )
    tenant_a = _make_tenant(TENANT_A_KEY)
    client, hc = _make_tms_client(fake)
    svc = ConversationService()

    async with db_session_factory() as session:
        lease = await svc.acquire_processing_lease(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv_id
        )

    async def _run_stop():
        async with db_session_factory() as session:
            return await svc.handle_inbound_customer_message(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                content="STOP",
                tms_client=client,
                tenant=tenant_a,
            )

    async def _run_takeover():
        async with db_session_factory() as session:
            try:
                return await svc.take_over_conversation(
                    session,
                    tms_key_hash=TENANT_A_HASH,
                    conversation_id=conv_id,
                    assigned_operator="Ops Lead",
                )
            except InvalidConversationTransitionError:
                return None

    async def _run_exec():
        async with db_session_factory() as session:
            try:
                return await svc.execute_confirmed_pending_action(
                    session,
                    tenant=tenant_a,
                    conversation_id=conv_id,
                    lease_id=lease.lease_id,
                    lease_generation=lease.lease_generation,
                    confirmation=PendingActionConfirmationRequest(
                        action_type="reattempt",
                        expected_action_version=1,
                        expected_action_fingerprint=fp,
                        expected_state_version=0,
                        canonical_payload={"date": "2026-12-25", "slot": "afternoon", "note": "confirmed"},
                    ),
                    tms_client=client,
                )
            except (StaleLeaseError, ConfirmationRejectedError):
                return None

    async with hc:
        stop_res, _tk_res, _exec_res = await asyncio.gather(
            _run_stop(), _run_takeover(), _run_exec()
        )

    # Regardless of scheduling winner, STOP suppression MUST win cleanly without deadlocks
    assert stop_res.is_stop is True
    assert stop_res.suppressed is True
    async with db_session_factory() as session:
        final_conv = await session.get(Conversation, conv_id)
        opt_count = (await session.execute(select(func.count()).select_from(CustomerOptOut))).scalar_one()
        assert final_conv is not None and final_conv.workflow_stage == "closed_opt_out"
        assert opt_count == 1


# ----------------------------------------------------------------------
# New Phase 3 Integrity & Exception Recovery Tests
# ----------------------------------------------------------------------


async def test_confirmation_payload_integrity_tampered_db_and_missing_state_version(
    db_session_factory,
) -> None:
    """Tampered DB payload/fingerprint, missing payload, and omitted state_version fail closed."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    _, _, conv_id, fp = await _seed_pending_conv(
        db_session_factory, fake, awb="DLV_P3_INT", ndr_id="NDR_P3_INT"
    )
    svc = ConversationService()

    # Omitting expected_state_version is rejected at schema boundary
    with pytest.raises(ValidationError):
        PendingActionConfirmationRequest(
            action_type="reattempt",
            expected_action_version=1,
            expected_action_fingerprint=fp,
            canonical_payload={"date": "2026-12-25", "slot": "afternoon", "note": "confirmed"},
        )

    async with db_session_factory() as session:
        lease = await svc.acquire_processing_lease(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv_id
        )

    # DB tampering: persisted pending_action_payload altered without updating stored fingerprint
    async with db_session_factory() as session:
        await session.execute(
            text(
                "UPDATE conversations SET pending_action_payload = CAST(:p AS jsonb) WHERE id = :cid"
            ),
            {"p": '{"date":"2026-12-29","slot":"afternoon","note":"confirmed"}', "cid": conv_id},
        )
        await session.commit()

    async with db_session_factory() as session:
        with pytest.raises(ConfirmationRejectedError, match="fingerprint mismatch"):
            await svc.claim_pending_action_execution(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                lease_id=lease.lease_id,
                lease_generation=lease.lease_generation,
                confirmation=PendingActionConfirmationRequest(
                    action_type="reattempt",
                    expected_action_version=1,
                    expected_action_fingerprint=fp,
                    expected_state_version=0,
                    canonical_payload={"date": "2026-12-29", "slot": "afternoon", "note": "confirmed"},
                ),
            )

    # DB missing payload: pending_action_payload = NULL
    async with db_session_factory() as session:
        await session.execute(
            text("UPDATE conversations SET pending_action_payload = NULL WHERE id = :cid"),
            {"cid": conv_id},
        )
        await session.commit()

    async with db_session_factory() as session:
        with pytest.raises(ConfirmationRejectedError, match="payload is missing"):
            await svc.claim_pending_action_execution(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                lease_id=lease.lease_id,
                lease_generation=lease.lease_generation,
                confirmation=PendingActionConfirmationRequest(
                    action_type="reattempt",
                    expected_action_version=1,
                    expected_action_fingerprint=fp,
                    expected_state_version=0,
                    canonical_payload={"date": "2026-12-25", "slot": "afternoon", "note": "confirmed"},
                ),
            )

    # Zero operations created and zero external TMS calls issued
    async with db_session_factory() as session:
        op_count = (await session.execute(select(func.count()).select_from(TmsOperation))).scalar_one()
        assert op_count == 0
    assert fake.request_log == []


async def test_exceptions_before_during_and_after_tms_dispatch(
    db_session_factory,
) -> None:
    """Audit all three exception windows: pre-Tx2 DTO error, in-dispatch error, post-dispatch DB error."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    tenant_a = _make_tenant(TENANT_A_KEY)
    client, hc = _make_tms_client(fake, max_retries=0)
    svc = ConversationService()

    async def resolver(key_hash: str) -> TenantContext | None:
        return tenant_a if key_hash == TENANT_A_HASH else None

    # 1. BEFORE external dispatch: invalid persisted TMS DTO rejected inside Tx2 (0 ops, 0 HTTP)
    bad_payload = {"date": "2026-12-25", "slot": "invalid_slot", "note": "bad"}
    _, _, conv_pre, fp_pre = await _seed_pending_conv(
        db_session_factory,
        fake,
        awb="DLV_P3_EPRE",
        ndr_id="NDR_P3_EPRE",
        pending_action_payload=bad_payload,
    )
    async with db_session_factory() as session:
        l_pre = await svc.acquire_processing_lease(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv_pre
        )
    async with hc:
        async with db_session_factory() as session:
            with pytest.raises(ConfirmationRejectedError, match="TMS schema validation"):
                await svc.execute_confirmed_pending_action(
                    session,
                    tenant=tenant_a,
                    conversation_id=conv_pre,
                    lease_id=l_pre.lease_id,
                    lease_generation=l_pre.lease_generation,
                    confirmation=PendingActionConfirmationRequest(
                        action_type="reattempt",
                        expected_action_version=1,
                        expected_action_fingerprint=fp_pre,
                        expected_state_version=0,
                        canonical_payload=bad_payload,
                    ),
                    tms_client=client,
                )
        async with db_session_factory() as session:
            c_pre = await session.get(Conversation, conv_pre)
            assert c_pre is not None and c_pre.workflow_stage == "awaiting_confirmation"
            op_count_pre = (await session.execute(select(func.count()).select_from(TmsOperation))).scalar_one()
            assert op_count_pre == 0

        # 2. DURING external dispatch: unexpected RuntimeError -> UNKNOWN_PENDING_RECONCILIATION,
        #    secret message not leaked, suppress_auto_replay=True prevents blind POST replay
        _, _, conv_dur, fp_dur = await _seed_pending_conv(
            db_session_factory, fake, awb="DLV_P3_EDUR", ndr_id="NDR_P3_EDUR"
        )
        async with db_session_factory() as session:
            l_dur = await svc.acquire_processing_lease(
                session, tms_key_hash=TENANT_A_HASH, conversation_id=conv_dur
            )

        async def _boom_during(_claim):
            raise RuntimeError("secret-token-must-not-leak")

        async with db_session_factory() as session:
            res_dur = await svc.execute_confirmed_pending_action(
                session,
                tenant=tenant_a,
                conversation_id=conv_dur,
                lease_id=l_dur.lease_id,
                lease_generation=l_dur.lease_generation,
                confirmation=PendingActionConfirmationRequest(
                    action_type="reattempt",
                    expected_action_version=1,
                    expected_action_fingerprint=fp_dur,
                    expected_state_version=0,
                    canonical_payload={"date": "2026-12-25", "slot": "afternoon", "note": "confirmed"},
                ),
                tms_client=client,
                tms_call=_boom_during,
            )
        assert res_dur.operation_status == OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value
        assert res_dur.error_code == "DISPATCH_EXCEPTION"
        assert res_dur.conversation_updated is True

        async with db_session_factory() as session:
            op_dur = await session.get(TmsOperation, res_dur.operation_id)
            c_dur = await session.get(Conversation, conv_dur)
            assert op_dur is not None
            assert op_dur.status == OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value
            assert op_dur.audit_metadata.get("suppress_auto_replay") is True
            assert op_dur.audit_metadata.get("dispatch_exception") == "RuntimeError"
            assert "secret-token" not in (op_dur.last_error_message or "")
            assert c_dur is not None and c_dur.workflow_stage == "awaiting_reconciliation"

        # Dispatcher reconciles DLV_P3_EDUR read-only via GET only (NO blind POST replay!)
        future_now = datetime.now(timezone.utc) + timedelta(minutes=5)
        dispatcher = TmsOperationDispatcher(
            session_factory=db_session_factory,
            tms_client=client,
            tenant_resolver=resolver,
            now_fn=lambda: future_now,
        )
        await dispatcher.dispatch_operation(
            tms_key_hash=TENANT_A_HASH, operation_id=res_dur.operation_id
        )
        assert not any(
            r["method"] == "POST" and r["path"] == "/v1/shipments/DLV_P3_EDUR/reattempt"
            for r in fake.request_log
        )

        # 3. AFTER external dispatch: TMS succeeded, then _persist_tms_outcome raises DB error ->
        #    marks UNKNOWN_PENDING_RECONCILIATION (suppress_auto_replay=True); dispatcher recovers
        #    to SUCCEEDED via read-only GET with ZERO duplicate POST calls!
        _, _, conv_aft, fp_aft = await _seed_pending_conv(
            db_session_factory, fake, awb="DLV_P3_EAFT", ndr_id="NDR_P3_EAFT"
        )
        async with db_session_factory() as session:
            l_aft = await svc.acquire_processing_lease(
                session, tms_key_hash=TENANT_A_HASH, conversation_id=conv_aft
            )

        class _FailingPersistRecovery(RecoveryService):
            async def _persist_tms_outcome(self, *args, **kwargs):
                raise RuntimeError("simulated-post-dispatch-db-error")

        async with db_session_factory() as session:
            res_aft = await svc.execute_confirmed_pending_action(
                session,
                tenant=tenant_a,
                conversation_id=conv_aft,
                lease_id=l_aft.lease_id,
                lease_generation=l_aft.lease_generation,
                confirmation=PendingActionConfirmationRequest(
                    action_type="reattempt",
                    expected_action_version=1,
                    expected_action_fingerprint=fp_aft,
                    expected_state_version=0,
                    canonical_payload={"date": "2026-12-25", "slot": "afternoon", "note": "confirmed"},
                ),
                tms_client=client,
                recovery_service=_FailingPersistRecovery(),
            )
        assert res_aft.operation_status == OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value
        assert res_aft.error_code == "POST_DISPATCH_PERSIST_ERROR"
        assert (
            len([r for r in fake.request_log if r["method"] == "POST" and r["path"] == "/v1/shipments/DLV_P3_EAFT/reattempt"])
            == 1
        )

        await dispatcher.dispatch_operation(
            tms_key_hash=TENANT_A_HASH, operation_id=res_aft.operation_id
        )
        assert (
            len([r for r in fake.request_log if r["method"] == "POST" and r["path"] == "/v1/shipments/DLV_P3_EAFT/reattempt"])
            == 1
        )
        async with db_session_factory() as session:
            op_aft = await session.get(TmsOperation, res_aft.operation_id)
            assert op_aft is not None and op_aft.status == OperationStatus.SUCCEEDED.value
            assert op_aft.reconciliation_outcome == "TIMELINE_MATCHED"


async def test_abandoned_in_progress_and_dispatcher_pending_exception_never_blindly_replay(
    db_session_factory,
) -> None:
    """Abandoned IN_PROGRESS (no last_http_status) and dispatcher dispatch exceptions reconcile read-only only."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    fake.seed_ndr(ndr_id="NDR_AB_NO", awb="DLV_AB_NO", payment_mode="COD")
    fake.seed_ndr(ndr_id="NDR_AB_YES", awb="DLV_AB_YES", payment_mode="COD")
    fake.seed_ndr(ndr_id="NDR_DP_EXC", awb="DLV_DP_EXC", payment_mode="COD")
    fake.shipments["DLV_AB_YES"]["opted_out"] = True
    fake.shipments["DLV_AB_YES"]["timeline"].append(
        {"at": datetime.now(timezone.utc).isoformat(), "event": "CUSTOMER_OPTED_OUT", "detail": ""}
    )

    now = datetime.now(timezone.utc)
    async with db_session_factory() as session:
        ships = {}
        for awb in ("DLV_AB_NO", "DLV_AB_YES", "DLV_DP_EXC"):
            s = Shipment(
                tms_key_hash=TENANT_A_HASH,
                awb=awb,
                brand="TestBrand",
                delivery_status="NDR",
                payment_mode="COD",
                cod_amount=500,
                customer_display_name="T*** C***",
                customer_phone_hash=hash_api_key(f"p_{awb}"),
                customer_phone_masked="91XXXXXX21",
                address_city="Bengaluru",
                address_pincode="560038",
                items_summary=[],
            )
            session.add(s)
            await session.flush()
            ships[awb] = s.id

        op_absent = TmsOperation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ships["DLV_AB_NO"],
            awb="DLV_AB_NO",
            operation_type="reattempt",
            status=OperationStatus.IN_PROGRESS.value,
            idempotency_key="prq-ab-no",
            request_fingerprint="1" * 64,
            request_payload={"date": "2026-12-25", "slot": "afternoon", "note": "x"},
            attempt_count=1,
            started_at=now - timedelta(seconds=180),
        )
        op_applied = TmsOperation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ships["DLV_AB_YES"],
            awb="DLV_AB_YES",
            operation_type="opt_out",
            status=OperationStatus.IN_PROGRESS.value,
            idempotency_key="prq-ab-yes",
            request_fingerprint="2" * 64,
            request_payload={},
            attempt_count=1,
            started_at=now - timedelta(seconds=180),
        )
        op_pending_exc = TmsOperation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ships["DLV_DP_EXC"],
            awb="DLV_DP_EXC",
            operation_type="reattempt",
            status=OperationStatus.PENDING.value,
            idempotency_key="prq-dp-exc",
            request_fingerprint="3" * 64,
            request_payload={"date": "2026-12-25", "slot": "afternoon", "note": "x"},
            attempt_count=0,
        )
        session.add_all([op_absent, op_applied, op_pending_exc])
        await session.commit()
        id_absent, id_applied, id_pending_exc = (
            op_absent.id,
            op_applied.id,
            op_pending_exc.id,
        )

    tenant_a = _make_tenant(TENANT_A_KEY)
    client, hc = _make_tms_client(fake, max_retries=0)

    async def resolver(key_hash: str) -> TenantContext | None:
        return tenant_a if key_hash == TENANT_A_HASH else None

    dispatcher = TmsOperationDispatcher(
        session_factory=db_session_factory,
        tms_client=client,
        tenant_resolver=resolver,
        now_fn=lambda: now,
    )
    async with hc:
        await dispatcher.dispatch_operation(
            tms_key_hash=TENANT_A_HASH, operation_id=id_absent
        )
        await dispatcher.dispatch_operation(
            tms_key_hash=TENANT_A_HASH, operation_id=id_applied
        )

        # Zero POST replays for either abandoned IN_PROGRESS operation!
        assert not any(
            r["method"] == "POST" and r["path"] in (
                "/v1/shipments/DLV_AB_NO/reattempt",
                "/v1/shipments/DLV_AB_YES/opt-out",
            )
            for r in fake.request_log
        )
        async with db_session_factory() as session:
            a_row = await session.get(TmsOperation, id_absent)
            y_row = await session.get(TmsOperation, id_applied)
            assert a_row is not None and a_row.status == OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value
            assert y_row is not None and y_row.status == OperationStatus.SUCCEEDED.value
            assert y_row.reconciliation_outcome == "TIMELINE_MATCHED"

        # PENDING op encountering unexpected exception in dispatcher marks UNKNOWN_PENDING_RECONCILIATION
        class _ExplodingClient:
            async def schedule_reattempt(self, *args, **kwargs):
                raise RuntimeError("unexpected-socket-boom")

            async def reconcile_write(self, *args, **kwargs):
                return await client.reconcile_write(*args, **kwargs)

        exc_dispatcher = TmsOperationDispatcher(
            session_factory=db_session_factory,
            tms_client=_ExplodingClient(),  # type: ignore[arg-type]
            tenant_resolver=resolver,
            now_fn=lambda: now,
        )
        outcome = await exc_dispatcher.dispatch_operation(
            tms_key_hash=TENANT_A_HASH, operation_id=id_pending_exc
        )
        assert outcome == "dispatched"
        # Next sweep after backoff reconciles read-only (0 POST replays!)
        later_dispatcher = TmsOperationDispatcher(
            session_factory=db_session_factory,
            tms_client=client,
            tenant_resolver=resolver,
            now_fn=lambda: now + timedelta(minutes=5),
        )
        await later_dispatcher.dispatch_operation(
            tms_key_hash=TENANT_A_HASH, operation_id=id_pending_exc
        )
    async with db_session_factory() as session:
        d_row = await session.get(TmsOperation, id_pending_exc)
        assert d_row is not None
        assert d_row.status == OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value
        assert d_row.last_error_code == "DISPATCH_EXCEPTION"
        assert d_row.audit_metadata.get("suppress_auto_replay") is True
    assert not any(
        r["method"] == "POST" and r["path"] == "/v1/shipments/DLV_DP_EXC/reattempt"
        for r in fake.request_log
    )
