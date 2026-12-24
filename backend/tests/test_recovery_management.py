"""Offline integration & unit tests for Stage 3 Recovery Management.

Uses FakeDelliveryTMSTransport (zero live TMS access) and isolated PostgreSQL
test database (`parcelresq_test`).
"""

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import asyncpg
import httpx
import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.database import create_engine_and_sessionmaker, get_db_session
from app.features.ndr.ingestion import NdrIngestionService
from app.features.recovery.models import CustomerOptOut, TmsOperation
from app.features.recovery.repository import get_operation_by_id
from app.features.recovery.router import get_recovery_service
from app.features.recovery.rules import (
    IST_ZONE,
    RecoveryRuleError,
    validate_address_fields,
    validate_no_prohibited_promises,
    validate_reattempt_rules,
)
from app.features.recovery.service import RecoveryService
from app.features.recovery.state_machine import (
    InvalidOperationTransitionError,
    OperationStatus,
    assert_valid_transition,
)
from app.integrations.dellivery_tms import (
    DelliveryTMSClient,
    NdrEventItem,
    PerKeyRateLimiterRegistry,
)
from app.main import create_app
from app.shared.dependencies import TenantContext, get_tms_client
from app.shared.security import hash_api_key, mask_api_key
from tests.fakes.fake_tms import FakeDelliveryTMSTransport, FaultAction

BACKEND_DIR = Path(__file__).resolve().parents[1]
TENANT_A_KEY = "tms_stage3_tenant_a_0001"
TENANT_B_KEY = "tms_stage3_tenant_b_0002"
FIXED_IST_NOW = datetime(2026, 12, 24, 14, 0, tzinfo=IST_ZONE)


def _build_test_db_url() -> str:
    base_url = Settings().require_database_url()
    return make_url(base_url).set(database="parcelresq_test").render_as_string(
        hide_password=False
    )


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


@pytest.fixture(scope="module")
def recovery_migrated_db_url() -> str:
    test_url = _build_test_db_url()
    asyncio.run(_ensure_test_database(test_url))
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", test_url)
    alembic_command.upgrade(cfg, "head")
    return test_url


@pytest.fixture()
async def db_session_factory(recovery_migrated_db_url: str):
    engine, session_factory = create_engine_and_sessionmaker(recovery_migrated_db_url)
    async with session_factory() as session:
        await session.execute(
            text(
                "TRUNCATE TABLE customer_opt_outs, tms_operations, ndr_cases, shipments CASCADE"
            )
        )
        await session.commit()
    try:
        yield session_factory
    finally:
        await engine.dispose()


def _make_fake_tms_client(
    fake_tms: FakeDelliveryTMSTransport,
    *,
    max_retries: int = 2,
) -> tuple[DelliveryTMSClient, httpx.AsyncClient]:
    async def fast_sleep(_: float) -> None:
        return None

    limiter = PerKeyRateLimiterRegistry(
        rpm_limit=100,
        window_seconds=60.0,
        sleep_fn=fast_sleep,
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


def _make_tenant(raw_key: str) -> TenantContext:
    return TenantContext(
        tms_key_hash=hash_api_key(raw_key),
        masked_key=mask_api_key(raw_key),
        _api_key=SecretStr(raw_key),
    )


def _mount_test_app(
    session_factory,
    tms_client: DelliveryTMSClient,
    *,
    now_fn=lambda: FIXED_IST_NOW,
):
    app = create_app()

    async def override_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_tms_client] = lambda: tms_client
    app.dependency_overrides[get_recovery_service] = lambda: RecoveryService(
        now_fn=now_fn, stale_in_progress_seconds=120
    )
    return app


async def _seed_local_ndr(
    session_factory,
    fake_tms: FakeDelliveryTMSTransport,
    *,
    api_key: str = TENANT_A_KEY,
    ndr_id: str = "NDRREC001",
    awb: str = "DLVREC001",
    reason_code: str = "CUSTOMER_NOT_REACHABLE",
    city: str = "Bengaluru",
    pincode: str = "560038",
) -> str:
    fake_tms.seed_ndr(
        ndr_id=ndr_id,
        awb=awb,
        reason_code=reason_code,
        city=city,
        pincode=pincode,
    )
    raw_item = next(n for n in fake_tms.ndrs if n["ndr_id"] == ndr_id)
    service = NdrIngestionService()
    async with session_factory() as session:
        await service.ingest_items(
            session,
            tms_key_hash=hash_api_key(api_key),
            items=[NdrEventItem.model_validate(raw_item)],
            source="polling",
        )
        row = (
            await session.execute(
                text(
                    "SELECT id FROM ndr_cases WHERE tms_key_hash = :tk AND ndr_id = :nid"
                ),
                {"tk": hash_api_key(api_key), "nid": ndr_id},
            )
        ).scalar_one()
        return str(row)


# ----------------------------------------------------------------------
# 1. State Machine & Deterministic Rules Engine Tests
# ----------------------------------------------------------------------


def test_operation_state_machine_valid_and_invalid_transitions() -> None:
    assert (
        assert_valid_transition(OperationStatus.PENDING, OperationStatus.IN_PROGRESS)
        == OperationStatus.IN_PROGRESS
    )
    assert (
        assert_valid_transition(
            OperationStatus.IN_PROGRESS, OperationStatus.UNKNOWN_PENDING_RECONCILIATION
        )
        == OperationStatus.UNKNOWN_PENDING_RECONCILIATION
    )
    assert (
        assert_valid_transition(
            OperationStatus.UNKNOWN_PENDING_RECONCILIATION, OperationStatus.RECONCILING
        )
        == OperationStatus.RECONCILING
    )
    assert (
        assert_valid_transition(OperationStatus.RECONCILING, OperationStatus.SUCCEEDED)
        == OperationStatus.SUCCEEDED
    )

    for bad_pair in [
        (OperationStatus.PENDING, OperationStatus.SUCCEEDED),
        (OperationStatus.SUCCEEDED, OperationStatus.FAILED),
        (OperationStatus.FAILED, OperationStatus.IN_PROGRESS),
        (OperationStatus.CANCELLED, OperationStatus.PENDING),
    ]:
        with pytest.raises(InvalidOperationTransitionError):
            assert_valid_transition(*bad_pair)


def test_rules_engine_ist_date_boundaries_sunday_and_slot() -> None:
    # UTC 2026-12-24 19:00 == 2026-12-25 00:30 IST (Friday)!
    utc_late = lambda: datetime(2026, 12, 24, 19, 0, tzinfo=timezone.utc)
    # Today in IST = 2026-12-25 (allowed)
    d0, s0 = validate_reattempt_rules("2026-12-25", "morning", now_fn=utc_late)
    assert d0.isoformat() == "2026-12-25" and s0 == "morning"

    # Today + 3 in IST = 2026-12-28 (Monday, allowed)
    d3, s3 = validate_reattempt_rules("2026-12-28", "EVENING", now_fn=utc_late)
    assert d3.isoformat() == "2026-12-28" and s3 == "evening"

    # Past date (2026-12-24 in IST) rejected
    with pytest.raises(RecoveryRuleError) as past_exc:
        validate_reattempt_rules("2026-12-24", "afternoon", now_fn=utc_late)
    assert past_exc.value.error_code == "PAST_DATE"

    # Beyond +3 days (2026-12-29) rejected
    with pytest.raises(RecoveryRuleError) as oow_exc:
        validate_reattempt_rules("2026-12-29", "afternoon", now_fn=utc_late)
    assert oow_exc.value.error_code == "OUT_OF_WINDOW"

    # Sunday (2026-12-27) rejected
    with pytest.raises(RecoveryRuleError) as sun_exc:
        validate_reattempt_rules("2026-12-27", "afternoon", now_fn=utc_late)
    assert sun_exc.value.error_code == "SUNDAY"

    # Invalid slot rejected
    with pytest.raises(RecoveryRuleError) as slot_exc:
        validate_reattempt_rules("2026-12-26", "midnight", now_fn=utc_late)
    assert slot_exc.value.error_code == "INVALID_SLOT"


def test_rules_engine_address_completeness_and_promise_guards() -> None:
    with pytest.raises(RecoveryRuleError) as no_house:
        validate_address_fields(
            line1="Shanti Apartments",
            landmark="SBI ATM",
            pincode="560038",
            city=None,
            fallback_city="Bengaluru",
        )
    assert no_house.value.error_code == "INCOMPLETE_ADDRESS"

    with pytest.raises(RecoveryRuleError) as no_landmark:
        validate_address_fields(
            line1="Flat 302, Shanti Apartments",
            landmark=" ",
            pincode="560038",
            city=None,
            fallback_city="Bengaluru",
        )
    assert no_landmark.value.error_code == "MISSING_LANDMARK"

    with pytest.raises(RecoveryRuleError) as bad_pin:
        validate_address_fields(
            line1="Flat 302, Shanti Apartments",
            landmark="SBI ATM",
            pincode="40002",
            city=None,
            fallback_city="Bengaluru",
        )
    assert bad_pin.value.error_code == "INVALID_PINCODE"

    for bad_text in [
        "Offering 10% off on prepaid",
        "Customer promised discount",
        "Will issue refund tomorrow",
        "Free delivery guaranteed",
    ]:
        with pytest.raises(RecoveryRuleError) as prom_exc:
            validate_no_prohibited_promises(bad_text)
        assert prom_exc.value.error_code == "PROHIBITED_PROMISE"


# ----------------------------------------------------------------------
# 2. Execution, Ledger, Idempotency & Concurrency Tests
# ----------------------------------------------------------------------


async def test_successful_reattempt_address_prepaid_rto_and_opt_out(
    db_session_factory,
) -> None:
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    ndr_reattempt = await _seed_local_ndr(
        db_session_factory, fake_tms, ndr_id="NDR1", awb="DLV1"
    )
    ndr_addr = await _seed_local_ndr(
        db_session_factory,
        fake_tms,
        ndr_id="NDR2",
        awb="DLV2",
        reason_code="ADDRESS_ISSUE",
        city="Bengaluru",
    )
    ndr_pay = await _seed_local_ndr(
        db_session_factory,
        fake_tms,
        ndr_id="NDR3",
        awb="DLV3",
        reason_code="COD_NOT_READY",
    )
    ndr_rto = await _seed_local_ndr(
        db_session_factory,
        fake_tms,
        ndr_id="NDR4",
        awb="DLV4",
        reason_code="CUSTOMER_REFUSED",
    )
    ndr_opt = await _seed_local_ndr(
        db_session_factory, fake_tms, ndr_id="NDR5", awb="DLV5"
    )

    tms_client, hc = _make_fake_tms_client(fake_tms)
    app = _mount_test_app(db_session_factory, tms_client)
    headers = {"X-TMS-API-Key": TENANT_A_KEY}

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api:
        # 1. Reattempt
        r1 = await api.post(
            "/api/recovery/reattempt",
            headers=headers,
            json={
                "awb": "DLV1",
                "ndr_case_id": ndr_reattempt,
                "date": "2026-12-25",
                "slot": "afternoon",
                "note": "Customer confirmed",
            },
        )
        assert r1.status_code == 200
        assert r1.json()["status"] == "SUCCEEDED"
        assert r1.json()["response_payload"]["status"] == "REATTEMPT_SCHEDULED"

        # 2. Address update (uses fallback city Bengaluru, no implicit reattempt, redacts line1)
        r2 = await api.post(
            "/api/recovery/address",
            headers=headers,
            json={
                "awb": "DLV2",
                "ndr_case_id": ndr_addr,
                "line1": "Flat 302, Shanti Apartments",
                "landmark": "SBI ATM",
                "pincode": "560038",
            },
        )
        assert r2.status_code == 200
        b2 = r2.json()
        assert b2["status"] == "SUCCEEDED"
        assert b2["request_payload"]["city"] == "Bengaluru"
        assert "Flat 302" not in str(b2["request_payload"]["line1"])
        assert b2["response_payload"]["status"] == "NDR"
        assert b2["response_payload"]["next_attempt"] is None
        assert not any(
            req["path"] == "/v1/shipments/DLV2/reattempt"
            for req in fake_tms.request_log
        )

        # Unserviceable pincode rejected (no operation persisted or sent)
        bad_pin = await api.post(
            "/api/recovery/address",
            headers=headers,
            json={
                "awb": "DLV2",
                "line1": "Flat 302, Shanti Apartments",
                "landmark": "SBI ATM",
                "pincode": "999999",
            },
        )
        assert bad_pin.status_code == 422
        assert bad_pin.json()["detail"]["error_code"] == "UNSERVICEABLE_PINCODE"

        # 3. COD to Prepaid returns TMS payment_link
        r3 = await api.post(
            "/api/recovery/prepaid",
            headers=headers,
            json={"awb": "DLV3", "ndr_case_id": ndr_pay},
        )
        assert r3.status_code == 200
        assert r3.json()["status"] == "SUCCEEDED"
        assert r3.json()["payment_link"] == "https://pay.dellivery.example/DLV3"

        # 4. RTO
        r4 = await api.post(
            "/api/recovery/rto",
            headers=headers,
            json={
                "awb": "DLV4",
                "ndr_case_id": ndr_rto,
                "reason": "Customer never ordered",
            },
        )
        assert r4.status_code == 200
        assert r4.json()["status"] == "SUCCEEDED"
        assert r4.json()["response_payload"]["status"] == "RTO_CONFIRMED"

        # 5. Opt-out + verify permanent suppression blocks subsequent actions
        r5 = await api.post(
            "/api/recovery/opt-out",
            headers=headers,
            json={"awb": "DLV5", "ndr_case_id": ndr_opt},
        )
        assert r5.status_code == 200
        assert r5.json()["status"] == "SUCCEEDED"
        assert r5.json()["response_payload"]["opted_out"] is True

        blocked = await api.post(
            "/api/recovery/reattempt",
            headers=headers,
            json={
                "awb": "DLV5",
                "date": "2026-12-26",
                "slot": "morning",
            },
        )
        assert blocked.status_code == 422
        assert blocked.json()["detail"]["error_code"] == "CUSTOMER_OPTED_OUT"


async def test_duplicate_logical_request_fingerprint_conflict_and_tenant_isolation(
    db_session_factory,
) -> None:
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY, TENANT_B_KEY})
    await _seed_local_ndr(
        db_session_factory, fake_tms, api_key=TENANT_A_KEY, ndr_id="NDRA1", awb="DLVA1"
    )
    tms_client, hc = _make_fake_tms_client(fake_tms)
    app = _mount_test_app(db_session_factory, tms_client)
    headers_a = {"X-TMS-API-Key": TENANT_A_KEY}
    headers_b = {"X-TMS-API-Key": TENANT_B_KEY}

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api:
        req_body = {
            "awb": "DLVA1",
            "date": "2026-12-25",
            "slot": "afternoon",
            "logical_id": "conv-same",
            "idempotency_key": "custom-key-001",
        }
        first = await api.post("/api/recovery/reattempt", headers=headers_a, json=req_body)
        assert first.status_code == 200
        op_id = first.json()["id"]

        # Duplicate identical request returns existing operation without a second TMS write
        second = await api.post(
            "/api/recovery/reattempt", headers=headers_a, json=req_body
        )
        assert second.status_code == 200
        assert second.json()["id"] == op_id
        post_calls = [r for r in fake_tms.request_log if r["method"] == "POST"]
        assert len(post_calls) == 1

        # Same idempotency key with DIFFERENT payload -> 409 Conflict
        conflict = await api.post(
            "/api/recovery/reattempt",
            headers=headers_a,
            json={**req_body, "slot": "evening"},
        )
        assert conflict.status_code == 409

        # Tenant isolation: Tenant B cannot access Tenant A's operation or shipment
        op_b = await api.get(f"/api/recovery/operations/{op_id}", headers=headers_b)
        assert op_b.status_code == 404
        list_b = await api.get("/api/recovery/operations", headers=headers_b)
        assert list_b.status_code == 200 and list_b.json()["total"] == 0
        write_b = await api.post(
            "/api/recovery/reattempt", headers=headers_b, json=req_body
        )
        assert write_b.status_code == 404


async def test_concurrent_duplicate_requests_execute_only_once(
    db_session_factory,
) -> None:
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    await _seed_local_ndr(
        db_session_factory, fake_tms, ndr_id="NDR_CONC", awb="DLV_CONC"
    )
    tms_client, hc = _make_fake_tms_client(fake_tms)
    app = _mount_test_app(db_session_factory, tms_client)
    headers = {"X-TMS-API-Key": TENANT_A_KEY}
    payload = {
        "awb": "DLV_CONC",
        "date": "2026-12-25",
        "slot": "morning",
        "idempotency_key": "concurrent-race-key",
    }

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api:
        responses = await asyncio.gather(
            *(
                api.post("/api/recovery/reattempt", headers=headers, json=payload)
                for _ in range(5)
            )
        )
        assert all(r.status_code == 200 for r in responses)
        ids = {r.json()["id"] for r in responses}
        assert len(ids) == 1
        post_calls = [r for r in fake_tms.request_log if r["method"] == "POST"]
        assert len(post_calls) == 1


# ----------------------------------------------------------------------
# 3. Failures, Ambiguous Outcomes & Restart Reconciliation Tests
# ----------------------------------------------------------------------


async def test_4xx_429_5xx_timeout_and_commit_then_reset_reconciliation(
    db_session_factory,
) -> None:
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    await _seed_local_ndr(db_session_factory, fake_tms, ndr_id="NDR_F1", awb="DLV_F1")
    await _seed_local_ndr(db_session_factory, fake_tms, ndr_id="NDR_F2", awb="DLV_F2")
    await _seed_local_ndr(db_session_factory, fake_tms, ndr_id="NDR_F3", awb="DLV_F3")
    await _seed_local_ndr(db_session_factory, fake_tms, ndr_id="NDR_F4", awb="DLV_F4")

    tms_client, hc = _make_fake_tms_client(fake_tms, max_retries=1)
    app = _mount_test_app(db_session_factory, tms_client)
    headers = {"X-TMS-API-Key": TENANT_A_KEY}

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api:
        # 1. TMS 4xx -> FAILED (never marks shipment scheduled)
        fake_tms.enqueue_fault(
            "POST",
            "/v1/shipments/DLV_F1/reattempt",
            FaultAction(
                status_code=422,
                body={"error": {"code": "CLOSED", "message": "Shipment closed"}},
            ),
        )
        r_4xx = await api.post(
            "/api/recovery/reattempt",
            headers=headers,
            json={"awb": "DLV_F1", "date": "2026-12-25", "slot": "morning"},
        )
        assert r_4xx.status_code == 200
        assert r_4xx.json()["status"] == "FAILED"
        assert r_4xx.json()["last_error_code"] == "CLOSED"

        # 2. TMS 429 Retry-After -> succeeds after waiting
        fake_tms.enqueue_fault(
            "POST",
            "/v1/shipments/DLV_F2/reattempt",
            FaultAction(status_code=429, headers={"Retry-After": "1"}),
        )
        r_429 = await api.post(
            "/api/recovery/reattempt",
            headers=headers,
            json={"awb": "DLV_F2", "date": "2026-12-25", "slot": "afternoon"},
        )
        assert r_429.status_code == 200
        assert r_429.json()["status"] == "SUCCEEDED"

        # 3. Exhausted 5xx / timeout before commit -> UNKNOWN_PENDING_RECONCILIATION
        for _ in range(2):
            fake_tms.enqueue_fault(
                "POST",
                "/v1/shipments/DLV_F3/reattempt",
                FaultAction(raise_exc=httpx.ReadTimeout),
            )
        r_unk = await api.post(
            "/api/recovery/reattempt",
            headers=headers,
            json={"awb": "DLV_F3", "date": "2026-12-26", "slot": "evening"},
        )
        assert r_unk.status_code == 200
        assert r_unk.json()["status"] == "UNKNOWN_PENDING_RECONCILIATION"
        op_unk_id = r_unk.json()["id"]
        orig_key = r_unk.json()["idempotency_key"]

        # Reconcile later: GET /shipments/DLV_F3 sees absent -> retries POST with SAME key -> SUCCEEDED!
        r_rec = await api.post(
            f"/api/recovery/operations/{op_unk_id}/reconcile",
            headers=headers,
        )
        assert r_rec.status_code == 200
        assert r_rec.json()["status"] == "SUCCEEDED"
        assert r_rec.json()["idempotency_key"] == orig_key
        f3_posts = [
            r
            for r in fake_tms.request_log
            if r["path"] == "/v1/shipments/DLV_F3/reattempt"
        ]
        assert {r["idempotency_key"] for r in f3_posts} == {orig_key}
        assert len(fake_tms.shipments["DLV_F3"]["timeline"]) == 2  # failed + 1 reattempt

        # 4. Commit-then-connection-reset across all attempts -> reconciled to SUCCEEDED with 0 dupes
        fake_tms.enqueue_fault(
            "POST",
            "/v1/shipments/DLV_F4/reattempt",
            FaultAction(raise_exc=httpx.RemoteProtocolError, commit_before_fault=True),
        )
        fake_tms.enqueue_fault(
            "POST",
            "/v1/shipments/DLV_F4/reattempt",
            FaultAction(status_code=500),
        )
        r_reset = await api.post(
            "/api/recovery/reattempt",
            headers=headers,
            json={"awb": "DLV_F4", "date": "2026-12-26", "slot": "morning"},
        )
        assert r_reset.status_code == 200
        assert r_reset.json()["status"] == "SUCCEEDED"
        assert r_reset.json()["reconciliation_outcome"] == "TIMELINE_MATCHED"
        assert len(fake_tms.shipments["DLV_F4"]["timeline"]) == 2


async def test_application_restart_reconciles_crashed_in_progress_operation(
    recovery_migrated_db_url: str,
    db_session_factory,
) -> None:
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    await _seed_local_ndr(
        db_session_factory, fake_tms, ndr_id="NDR_CRASH", awb="DLV_CRASH"
    )
    tenant_hash = hash_api_key(TENANT_A_KEY)

    # Simulate a crash mid-flight: row persisted as IN_PROGRESS, and TMS already received the write
    async with db_session_factory() as session:
        ship_id = (
            await session.execute(
                text("SELECT id FROM shipments WHERE tms_key_hash = :tk AND awb = 'DLV_CRASH'"),
                {"tk": tenant_hash},
            )
        ).scalar_one()
        crashed_op = TmsOperation(
            tms_key_hash=tenant_hash,
            shipment_id=ship_id,
            awb="DLV_CRASH",
            operation_type="reattempt",
            status=OperationStatus.IN_PROGRESS.value,
            idempotency_key="prq-reattempt-crashed-key",
            request_fingerprint="fp-crash-1",
            request_payload={"date": "2026-12-26", "slot": "evening", "note": "Crash test"},
            attempt_count=1,
            started_at=datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc),
        )
        session.add(crashed_op)
        await session.commit()
        crashed_op_id = crashed_op.id

    # Simulate that TMS had already applied that reattempt before the crash
    fake_tms.shipments["DLV_CRASH"]["status"] = "REATTEMPT_SCHEDULED"
    fake_tms.shipments["DLV_CRASH"]["next_attempt"] = {
        "date": "2026-12-26",
        "slot": "evening",
    }
    fake_tms.shipments["DLV_CRASH"]["timeline"].append(
        {
            "at": "2026-12-24T10:00:02Z",
            "event": "REATTEMPT_SCHEDULED",
            "detail": "2026-12-26 evening: Crash test",
        }
    )

    # Boot fresh engine & app after restart
    engine2, sf2 = create_engine_and_sessionmaker(recovery_migrated_db_url)
    tms_client2, hc2 = _make_fake_tms_client(fake_tms)
    app2 = _mount_test_app(sf2, tms_client2)
    try:
        async with hc2, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app2), base_url="http://testserver"
        ) as api2:
            recon = await api2.post(
                f"/api/recovery/operations/{crashed_op_id}/reconcile?force_stale_in_progress=true",
                headers={"X-TMS-API-Key": TENANT_A_KEY},
            )
            assert recon.status_code == 200
            body = recon.json()
            assert body["status"] == "SUCCEEDED"
            assert body["reconciliation_outcome"] == "TIMELINE_MATCHED"
            # Verify NO duplicate POST was sent after restart!
            assert not any(r["method"] == "POST" for r in fake_tms.request_log)
    finally:
        await engine2.dispose()
