"""Offline integration & unit tests for Stage 3 Recovery Management.

Uses FakeDelliveryTMSTransport (zero live TMS access) and isolated PostgreSQL
test database (`parcelresq_test`).
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import asyncpg
import httpx
import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from pydantic import SecretStr, ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import create_engine_and_sessionmaker, get_db_session
from app.features.ndr.ingestion import NdrIngestionService
from app.features.ndr.models import NdrCase, Shipment
from app.features.recovery.models import CustomerOptOut, TmsOperation
from app.features.recovery.schemas import TmsOperationResponse
from app.features.recovery.repository import (
    claim_for_reconciliation,
    get_operation_by_id,
)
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
OPS_TEST_KEY = "ops_test_secret_rec_001"
WEBHOOK_TEST_SECRET = "wh_test_secret_rec_001"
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
    settings_override: Settings | None = None,
):
    app = create_app()

    async def override_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    effective_settings = settings_override or Settings(
        ops_api_key=SecretStr(OPS_TEST_KEY),
        webhook_ingest_secret=SecretStr(WEBHOOK_TEST_SECRET),
        dellivery_tms_api_key=SecretStr(TENANT_A_KEY),
    )

    app.dependency_overrides[get_settings] = lambda: effective_settings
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
    headers = {"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_A_KEY}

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
    headers_a = {"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_A_KEY}
    headers_b = {"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_B_KEY}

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
    headers = {"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_A_KEY}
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
    headers = {"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_A_KEY}

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api:
        # 1a. Verified pre-mutation 422 (BAD_DATE) -> FAILED without retry
        fake_tms.enqueue_fault(
            "POST",
            "/v1/shipments/DLV_F1/reattempt",
            FaultAction(
                status_code=422,
                body={"error": {"code": "BAD_DATE", "message": "Invalid date window"}},
            ),
        )
        r_4xx = await api.post(
            "/api/recovery/reattempt",
            headers=headers,
            json={"awb": "DLV_F1", "date": "2026-12-25", "slot": "morning"},
        )
        assert r_4xx.status_code == 200
        assert r_4xx.json()["status"] == "FAILED"
        assert r_4xx.json()["last_error_code"] == "BAD_DATE"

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
            started_at=datetime.now(timezone.utc) - timedelta(minutes=10),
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
                f"/api/recovery/operations/{crashed_op_id}/reconcile",
                headers={"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_A_KEY},
            )
            assert recon.status_code == 200
            body = recon.json()
            assert body["status"] == "SUCCEEDED"
            assert body["reconciliation_outcome"] == "TIMELINE_MATCHED"
            # Verify NO duplicate POST was sent after restart!
            assert not any(r["method"] == "POST" for r in fake_tms.request_log)
    finally:
        await engine2.dispose()


# ----------------------------------------------------------------------
# 4. Stage 3.5 Phase B1: Recovery Auth & Stale Threshold Enforcement
# ----------------------------------------------------------------------


async def test_b1_recovery_endpoints_fail_closed_and_reject_tms_or_webhook_creds(
    db_session_factory,
) -> None:
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    await _seed_local_ndr(
        db_session_factory, fake_tms, ndr_id="NDR_B1", awb="DLV_B1"
    )

    mutation_calls = [
        ("POST", "/api/recovery/reattempt", {"awb": "DLV_B1", "date": "2026-12-25", "slot": "morning"}),
        ("POST", "/api/recovery/address", {"awb": "DLV_B1", "line1": "12 MG Road", "landmark": "Metro", "pincode": "560038"}),
        ("POST", "/api/recovery/prepaid", {"awb": "DLV_B1"}),
        ("POST", "/api/recovery/rto", {"awb": "DLV_B1", "reason": "Customer refused"}),
        ("POST", "/api/recovery/opt-out", {"awb": "DLV_B1"}),
        ("POST", f"/api/recovery/operations/{uuid4()}/reconcile", None),
    ]
    read_calls = [
        ("GET", "/api/recovery/operations"),
        ("GET", f"/api/recovery/operations/{uuid4()}"),
    ]

    # 1. Missing server OPS_API_KEY fails closed with HTTP 503 (even with default TMS key set)
    tms_unconf, hc_unconf = _make_fake_tms_client(fake_tms)
    app_unconf = _mount_test_app(
        db_session_factory,
        tms_unconf,
        settings_override=Settings(
            environment="development",
            ops_api_key=None,
            webhook_ingest_secret=SecretStr(WEBHOOK_TEST_SECRET),
            dellivery_tms_api_key=SecretStr(TENANT_A_KEY),
        ),
    )
    async with hc_unconf, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_unconf), base_url="http://testserver"
    ) as api_unconf:
        for method, path in read_calls:
            assert (await api_unconf.request(method, path)).status_code == 503
        for method, path, body in mutation_calls:
            assert (await api_unconf.request(method, path, json=body)).status_code == 503

    # 2. Configured server rejects missing, wrong, webhook-only, TMS-only, and malformed creds
    tms_client, hc = _make_fake_tms_client(fake_tms)
    app = _mount_test_app(db_session_factory, tms_client)
    bad_header_sets = [
        {},
        {"X-TMS-API-Key": TENANT_A_KEY},
        {"Authorization": f"Bearer {TENANT_A_KEY}"},
        {"X-Webhook-Token": WEBHOOK_TEST_SECRET},
        {"X-Ops-API-Key": "wrong_ops_key"},
        {"X-Ops-API-Key": OPS_TEST_KEY, "Authorization": "Basic dXNlcjpwYXNz"},
        {"X-Ops-API-Key": OPS_TEST_KEY, "Authorization": "Bearer "},
    ]
    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api:
        for hdrs in bad_header_sets:
            for method, path in read_calls:
                assert (await api.request(method, path, headers=hdrs)).status_code == 401
            for method, path, body in mutation_calls:
                assert (
                    await api.request(method, path, headers=hdrs, json=body)
                ).status_code == 401

    assert fake_tms.request_log == []
    async with db_session_factory() as session:
        op_count = (
            await session.execute(select(func.count()).select_from(TmsOperation))
        ).scalar_one()
        assert op_count == 0


async def test_b1_force_stale_bypass_removed_and_120s_threshold_enforced(
    db_session_factory,
) -> None:
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    await _seed_local_ndr(
        db_session_factory, fake_tms, ndr_id="NDR_FRESH", awb="DLV_FRESH"
    )
    tenant_hash = hash_api_key(TENANT_A_KEY)

    async with db_session_factory() as session:
        ship_id = (
            await session.execute(
                text("SELECT id FROM shipments WHERE tms_key_hash = :tk AND awb = 'DLV_FRESH'"),
                {"tk": tenant_hash},
            )
        ).scalar_one()
        fresh_op = TmsOperation(
            tms_key_hash=tenant_hash,
            shipment_id=ship_id,
            awb="DLV_FRESH",
            operation_type="reattempt",
            status=OperationStatus.IN_PROGRESS.value,
            idempotency_key="prq-reattempt-fresh-key",
            request_fingerprint="fp-fresh-1",
            request_payload={"date": "2026-12-26", "slot": "morning", "note": "Fresh"},
            attempt_count=1,
            started_at=datetime.now(timezone.utc) - timedelta(seconds=10),
        )
        session.add(fresh_op)
        await session.commit()
        fresh_op_id = fresh_op.id

    tms_client, hc = _make_fake_tms_client(fake_tms)
    app = _mount_test_app(db_session_factory, tms_client)
    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api:
        # Attempting request-level override query parameter MUST NOT bypass 120s guard
        resp = await api.post(
            f"/api/recovery/operations/{fresh_op_id}/reconcile?force_stale_in_progress=true",
            headers={"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_A_KEY},
        )
        assert resp.status_code == 409

    # Verify fresh IN_PROGRESS row stays untouched and zero TMS calls occurred
    assert fake_tms.request_log == []
    async with db_session_factory() as session:
        op_after = await get_operation_by_id(
            session, tms_key_hash=tenant_hash, operation_id=fresh_op_id
        )
        assert op_after is not None
        assert op_after.status == OperationStatus.IN_PROGRESS.value

        # Verify threshold is strictly enforced at both service and repository boundaries
        with pytest.raises(ValueError, match=">= 120"):
            RecoveryService(stale_in_progress_seconds=0)
        with pytest.raises(ValueError, match=">= 120"):
            await claim_for_reconciliation(
                session,
                tms_key_hash=tenant_hash,
                operation_id=fresh_op_id,
                stale_in_progress_seconds=30,
            )


# ----------------------------------------------------------------------
# 5. Stage 3.5 B2 SEC-012: PostgreSQL Composite Tenant FK Enforcement
# ----------------------------------------------------------------------


async def test_sec012_composite_tenant_foreign_keys_and_delete_behavior(
    db_session_factory,
) -> None:
    """Verify PostgreSQL enforces composite tenant FKs and preserves ON DELETE behavior."""
    tenant_a_hash = hash_api_key(TENANT_A_KEY)
    tenant_b_hash = hash_api_key(TENANT_B_KEY)

    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY, TENANT_B_KEY})
    ndr_a_id_str = await _seed_local_ndr(
        db_session_factory, fake_tms, api_key=TENANT_A_KEY, ndr_id="NDR_FK_A", awb="DLV_FK_A"
    )
    ndr_b_id_str = await _seed_local_ndr(
        db_session_factory, fake_tms, api_key=TENANT_B_KEY, ndr_id="NDR_FK_B", awb="DLV_FK_B"
    )

    async with db_session_factory() as session:
        ship_a_id = (
            await session.execute(
                text("SELECT id FROM shipments WHERE tms_key_hash = :tk AND awb = 'DLV_FK_A'"),
                {"tk": tenant_a_hash},
            )
        ).scalar_one()
        ship_b_id = (
            await session.execute(
                text("SELECT id FROM shipments WHERE tms_key_hash = :tk AND awb = 'DLV_FK_B'"),
                {"tk": tenant_b_hash},
            )
        ).scalar_one()

        # Verify expected composite FK & unique constraints exist in pg_constraint
        con_rows = (
            await session.execute(
                text(
                    "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                    "WHERE conname IN ("
                    "'uq_shipments_tenant_id', 'uq_ndr_cases_tenant_id', 'uq_tms_operations_tenant_id', "
                    "'fk_ndr_cases_tenant_shipment', 'fk_tms_operations_tenant_shipment', "
                    "'fk_tms_operations_tenant_ndr_case', 'fk_opt_outs_tenant_operation'"
                    ")"
                )
            )
        ).all()
        con_defs = {name: defn for name, defn in con_rows}
        assert len(con_defs) == 7
        assert "ON DELETE SET NULL (ndr_case_id)" in con_defs["fk_tms_operations_tenant_ndr_case"]

        # 1. Same-tenant links (with NDR + with nullable ndr_case_id=NULL) succeed
        op_with_ndr_id = uuid4()
        op_null_ndr_id = uuid4()
        await session.execute(
            text(
                "INSERT INTO tms_operations "
                "(id, tms_key_hash, shipment_id, awb, ndr_case_id, operation_type, status, "
                "idempotency_key, request_fingerprint, request_payload, attempt_count, audit_metadata) "
                "VALUES (:id, :tk, :sid, 'DLV_FK_A', :nid, 'reattempt', 'SUCCEEDED', "
                "'idem-fk-1', 'fp-1', '{}'::jsonb, 1, '{}'::jsonb)"
            ),
            {"id": op_with_ndr_id, "tk": tenant_a_hash, "sid": ship_a_id, "nid": ndr_a_id_str},
        )
        await session.execute(
            text(
                "INSERT INTO tms_operations "
                "(id, tms_key_hash, shipment_id, awb, ndr_case_id, operation_type, status, "
                "idempotency_key, request_fingerprint, request_payload, attempt_count, audit_metadata) "
                "VALUES (:id, :tk, :sid, 'DLV_FK_A', NULL, 'opt_out', 'SUCCEEDED', "
                "'idem-fk-2', 'fp-2', '{}'::jsonb, 1, '{}'::jsonb)"
            ),
            {"id": op_null_ndr_id, "tk": tenant_a_hash, "sid": ship_a_id},
        )
        opt_out_id = uuid4()
        await session.execute(
            text(
                "INSERT INTO customer_opt_outs "
                "(id, tms_key_hash, customer_phone_hash, awb, tms_operation_id) "
                "VALUES (:id, :tk, :ph, 'DLV_FK_A', :opid)"
            ),
            {"id": opt_out_id, "tk": tenant_a_hash, "ph": "a" * 64, "opid": op_null_ndr_id},
        )
        await session.commit()

        # 2. Cross-tenant NDR -> shipment rejected by PostgreSQL
        with pytest.raises(IntegrityError):
            await session.execute(
                text(
                    "INSERT INTO ndr_cases "
                    "(id, shipment_id, tms_key_hash, ndr_id, awb, reason_code, courier_remark, "
                    "attempt_no, attempted_at, ndr_status, ingestion_source) "
                    "VALUES (:id, :sid, :tk, 'NDR_CROSS_1', 'DLV_FK_A', 'ADDRESS_ISSUE', 'bad', "
                    "1, NOW(), 'open', 'polling')"
                ),
                {"id": uuid4(), "sid": ship_a_id, "tk": tenant_b_hash},
            )
        await session.rollback()

        # 3. Cross-tenant operation -> shipment rejected by PostgreSQL
        with pytest.raises(IntegrityError):
            await session.execute(
                text(
                    "INSERT INTO tms_operations "
                    "(id, tms_key_hash, shipment_id, awb, ndr_case_id, operation_type, status, "
                    "idempotency_key, request_fingerprint, request_payload, attempt_count, audit_metadata) "
                    "VALUES (:id, :tk, :sid, 'DLV_FK_A', NULL, 'reattempt', 'PENDING', "
                    "'idem-cross-ship', 'fp-c1', '{}'::jsonb, 0, '{}'::jsonb)"
                ),
                {"id": uuid4(), "tk": tenant_b_hash, "sid": ship_a_id},
            )
        await session.rollback()

        # 4. Cross-tenant operation -> NDR case (using Tenant B's own shipment + Tenant A's NDR) rejected
        with pytest.raises(IntegrityError):
            await session.execute(
                text(
                    "INSERT INTO tms_operations "
                    "(id, tms_key_hash, shipment_id, awb, ndr_case_id, operation_type, status, "
                    "idempotency_key, request_fingerprint, request_payload, attempt_count, audit_metadata) "
                    "VALUES (:id, :tk, :sid, 'DLV_FK_B', :nid, 'reattempt', 'PENDING', "
                    "'idem-cross-ndr', 'fp-c2', '{}'::jsonb, 0, '{}'::jsonb)"
                ),
                {"id": uuid4(), "tk": tenant_b_hash, "sid": ship_b_id, "nid": ndr_a_id_str},
            )
        await session.rollback()

        # 5. Cross-tenant opt-out -> operation rejected by PostgreSQL
        with pytest.raises(IntegrityError):
            await session.execute(
                text(
                    "INSERT INTO customer_opt_outs "
                    "(id, tms_key_hash, customer_phone_hash, awb, tms_operation_id) "
                    "VALUES (:id, :tk, :ph, 'DLV_FK_A', :opid)"
                ),
                {"id": uuid4(), "tk": tenant_b_hash, "ph": "b" * 64, "opid": op_null_ndr_id},
            )
        await session.rollback()

        # 6. ON DELETE SET NULL (ndr_case_id): deleting Tenant A's NDR keeps op and preserves tms_key_hash
        await session.execute(
            text("DELETE FROM ndr_cases WHERE id = :nid AND tms_key_hash = :tk"),
            {"nid": ndr_a_id_str, "tk": tenant_a_hash},
        )
        await session.commit()
        op_row = (
            await session.execute(
                text("SELECT tms_key_hash, ndr_case_id FROM tms_operations WHERE id = :id"),
                {"id": op_with_ndr_id},
            )
        ).one()
        assert op_row.tms_key_hash == tenant_a_hash
        assert op_row.ndr_case_id is None

        # 7. ON DELETE RESTRICT: deleting op referenced by customer_opt_outs fails
        with pytest.raises(IntegrityError):
            await session.execute(
                text("DELETE FROM tms_operations WHERE id = :id"),
                {"id": op_null_ndr_id},
            )
        await session.rollback()

        # 8. ON DELETE CASCADE: deleting Tenant B's shipment cascades its NDR and ops cleanly
        op_b_id = uuid4()
        await session.execute(
            text(
                "INSERT INTO tms_operations "
                "(id, tms_key_hash, shipment_id, awb, ndr_case_id, operation_type, status, "
                "idempotency_key, request_fingerprint, request_payload, attempt_count, audit_metadata) "
                "VALUES (:id, :tk, :sid, 'DLV_FK_B', :nid, 'reattempt', 'PENDING', "
                "'idem-del-b', 'fp-del', '{}'::jsonb, 0, '{}'::jsonb)"
            ),
            {"id": op_b_id, "tk": tenant_b_hash, "sid": ship_b_id, "nid": ndr_b_id_str},
        )
        await session.commit()
        await session.execute(
            text("DELETE FROM shipments WHERE id = :sid AND tms_key_hash = :tk"),
            {"sid": ship_b_id, "tk": tenant_b_hash},
        )
        await session.commit()
        rem_b_ops = (
            await session.execute(
                text("SELECT COUNT(*) FROM tms_operations WHERE tms_key_hash = :tk"),
                {"tk": tenant_b_hash},
            )
        ).scalar_one()
        assert rem_b_ops == 0


async def test_sec012_migration_preflight_blocks_inconsistent_data_and_downgrade_works(
    recovery_migrated_db_url: str,
    db_session_factory,
) -> None:
    """Verify migration downgrade, preflight mismatch abort across all 4 FKs, and clean upgrade."""
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", recovery_migrated_db_url)

    tenant_a_hash = hash_api_key(TENANT_A_KEY)
    tenant_b_hash = hash_api_key(TENANT_B_KEY)

    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    await _seed_local_ndr(
        db_session_factory, fake_tms, api_key=TENANT_A_KEY, ndr_id="NDR_PRE_A", awb="DLV_PRE_A"
    )

    # Downgrade 6ec6fb055bb9 -> 978893e6d221 on parcelresq_test so single-col FKs allow seeding mismatches
    await asyncio.to_thread(alembic_command.downgrade, cfg, "978893e6d221")
    bad_opt_id = uuid4()
    bad_ndr_id = uuid4()
    try:
        async with db_session_factory() as session:
            ship_a_id = (
                await session.execute(
                    text("SELECT id FROM shipments WHERE tms_key_hash = :tk AND awb = 'DLV_PRE_A'"),
                    {"tk": tenant_a_hash},
                )
            ).scalar_one()
            op_a_id = uuid4()
            await session.execute(
                text(
                    "INSERT INTO tms_operations "
                    "(id, tms_key_hash, shipment_id, awb, ndr_case_id, operation_type, status, "
                    "idempotency_key, request_fingerprint, request_payload, attempt_count, audit_metadata) "
                    "VALUES (:id, :tk, :sid, 'DLV_PRE_A', NULL, 'opt_out', 'SUCCEEDED', "
                    "'idem-pre-a', 'fp-pre', '{}'::jsonb, 1, '{}'::jsonb)"
                ),
                {"id": op_a_id, "tk": tenant_a_hash, "sid": ship_a_id},
            )
            # Insert cross-tenant customer_opt_outs AND cross-tenant ndr_cases rows
            await session.execute(
                text(
                    "INSERT INTO customer_opt_outs "
                    "(id, tms_key_hash, customer_phone_hash, awb, tms_operation_id) "
                    "VALUES (:id, :tk, :ph, 'DLV_PRE_A', :opid)"
                ),
                {"id": bad_opt_id, "tk": tenant_b_hash, "ph": "c" * 64, "opid": op_a_id},
            )
            await session.execute(
                text(
                    "INSERT INTO ndr_cases "
                    "(id, shipment_id, tms_key_hash, ndr_id, awb, reason_code, courier_remark, "
                    "attempt_no, attempted_at, ndr_status, ingestion_source) "
                    "VALUES (:id, :sid, :tk, 'NDR_BAD_PRE', 'DLV_PRE_A', 'ADDRESS_ISSUE', 'bad', "
                    "1, NOW(), 'open', 'polling')"
                ),
                {"id": bad_ndr_id, "sid": ship_a_id, "tk": tenant_b_hash},
            )
            await session.commit()

        # Upgrading with inconsistent data MUST abort cleanly in preflight
        with pytest.raises(RuntimeError) as preflight_exc:
            await asyncio.to_thread(alembic_command.upgrade, cfg, "head")
        err_msg = str(preflight_exc.value)
        assert "ndr_cases -> shipments" in err_msg
        assert "customer_opt_outs -> tms_operations" in err_msg

        # Clean up inconsistent rows and verify upgrade + check succeed cleanly
        async with db_session_factory() as session:
            await session.execute(
                text("DELETE FROM customer_opt_outs WHERE id = :id"), {"id": bad_opt_id}
            )
            await session.execute(
                text("DELETE FROM ndr_cases WHERE id = :id"), {"id": bad_ndr_id}
            )
            await session.commit()

        await asyncio.to_thread(alembic_command.upgrade, cfg, "head")
        await asyncio.to_thread(alembic_command.check, cfg)
    finally:
        # Ensure test DB always ends at head regardless of assertion outcomes
        async with db_session_factory() as session:
            await session.execute(
                text("DELETE FROM customer_opt_outs WHERE id = :id"), {"id": bad_opt_id}
            )
            await session.execute(
                text("DELETE FROM ndr_cases WHERE id = :id"), {"id": bad_ndr_id}
            )
            await session.commit()
        await asyncio.to_thread(alembic_command.upgrade, cfg, "head")


# ----------------------------------------------------------------------
# 6. Stage 3.5 B2 SEC-018: Strict Request Schema Validation
# ----------------------------------------------------------------------


async def test_sec018_strict_request_validation_rejects_extra_and_missing_fields(
    db_session_factory,
) -> None:
    """Reject unknown top-level/nested fields with clean 422 while preserving optional fields."""
    from app.features.recovery.schemas import StrictRequestModel

    class _NestedStrict(StrictRequestModel):
        tag: str

    class _ParentStrict(StrictRequestModel):
        nested: _NestedStrict

    with pytest.raises(ValidationError) as nested_exc:
        _ParentStrict.model_validate({"nested": {"tag": "ok", "evil": 1}})
    assert any(err["type"] == "extra_forbidden" for err in nested_exc.value.errors())

    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    await _seed_local_ndr(
        db_session_factory, fake_tms, ndr_id="NDR_S18", awb="DLV_S18", city="Bengaluru"
    )
    tms_client, hc = _make_fake_tms_client(fake_tms)
    app = _mount_test_app(db_session_factory, tms_client)
    headers = {"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_A_KEY}

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api:
        extra_cases = [
            (
                "/api/recovery/reattempt",
                {
                    "awb": "DLV_S18",
                    "date": "2026-12-25",
                    "slot": "morning",
                    "status": "SUCCEEDED",
                    "tms_key_hash": "spoof",
                },
            ),
            (
                "/api/recovery/address",
                {
                    "awb": "DLV_S18",
                    "line1": "Flat 101",
                    "landmark": "Metro",
                    "pincode": "560038",
                    "attempt_count": 99,
                },
            ),
            ("/api/recovery/prepaid", {"awb": "DLV_S18", "payment_link": "https://evil.test"}),
            ("/api/recovery/rto", {"awb": "DLV_S18", "reason": "Refused", "extra_field": True}),
            ("/api/recovery/opt-out", {"awb": "DLV_S18", "opted_out": False}),
            (
                f"/api/recovery/operations/{uuid4()}/reconcile",
                {"line1": "Flat 101", "force": True},
            ),
        ]
        for path, payload in extra_cases:
            resp = await api.post(path, headers=headers, json=payload)
            assert resp.status_code == 422
            body = resp.json()
            assert isinstance(body["detail"], list)
            assert body["detail"][0]["type"] == "extra_forbidden"
            # Verify raw echoed inputs and Pydantic doc URLs are stripped
            assert "input" not in body["detail"][0]
            assert "errors.pydantic.dev" not in resp.text

        # Missing required fields -> clean 422
        missing_resp = await api.post(
            "/api/recovery/reattempt", headers=headers, json={"awb": "DLV_S18"}
        )
        assert missing_resp.status_code == 422

        # Legitimate optional fields omitted cleanly -> succeeds
        ok_resp = await api.post(
            "/api/recovery/reattempt",
            headers=headers,
            json={"awb": "DLV_S18", "date": "2026-12-25", "slot": "afternoon"},
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json()["status"] == "SUCCEEDED"

    assert len([r for r in fake_tms.request_log if r["method"] == "POST"]) == 1


async def test_sec020_prepaid_valid_https_preserves_link_and_redacts_query_logs(
    db_session_factory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Valid HTTPS payment links pass untouched while URL queries are redacted in logs."""
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    fake_tms.seed_ndr(ndr_id="NDR_S20_OK", awb="DLV_S20_OK")
    valid_query_url = "https://pay.dellivery.example/DLV_S20_OK?token=top_secret_token_999&sig=xyz"
    fake_tms.enqueue_fault(
        "POST",
        "/v1/shipments/DLV_S20_OK/payment-mode",
        FaultAction(
            status_code=200,
            commit_before_fault=True,
            body={
                "awb": "DLV_S20_OK",
                "status": "NDR",
                "payment_mode": "PREPAID_PENDING",
                "payment_link": valid_query_url,
                "opted_out": False,
                "address": {"line1": "108, Civil Lines", "city": "Mumbai", "pincode": "400013"},
            },
        ),
    )

    tms_client, hc = _make_fake_tms_client(fake_tms)
    app = _mount_test_app(db_session_factory, tms_client)
    headers = {"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_A_KEY}

    with caplog.at_level(logging.DEBUG):
        async with hc, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as api:
            await api.post("/api/ndr/poll", headers=headers)
            resp = await api.post(
                "/api/recovery/prepaid", headers=headers, json={"awb": "DLV_S20_OK"}
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["status"] == OperationStatus.SUCCEEDED.value
            assert body["payment_link"] == valid_query_url

    log_blob = "\n".join(caplog.messages)
    assert "top_secret_token_999" not in log_blob
    assert "sig=xyz" not in log_blob


async def test_sec020_prepaid_invalid_payment_links_enter_reconciliation_without_replay(
    db_session_factory,
) -> None:
    """Invalid TMS payment links never mark SUCCEEDED, never fail blindly, and never replay POST."""
    invalid_links = [
        "http://pay.dellivery.example/insecure",
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "https:///missing-host",
        "https://not a valid url",
        "https://user:pass@pay.dellivery.example/pay",
        "https://pay.dellivery.example/" + ("a" * 230),
    ]

    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    for idx, bad_link in enumerate(invalid_links):
        awb = f"DLV_S20_BAD_{idx}"
        fake_tms.seed_ndr(ndr_id=f"NDR_S20_BAD_{idx}", awb=awb)
        fake_tms.enqueue_fault(
            "POST",
            f"/v1/shipments/{awb}/payment-mode",
            FaultAction(
                status_code=200,
                commit_before_fault=False,
                body={
                    "awb": awb,
                    "status": "NDR",
                    "payment_mode": "PREPAID_PENDING",
                    "payment_link": bad_link,
                    "opted_out": False,
                    "address": {"line1": "108, Civil Lines", "city": "Mumbai", "pincode": "400013"},
                },
            ),
        )

    # External mutation case: TMS flips shipment to PREPAID_PENDING with unsafe link
    ext_awb = "DLV_S20_EXT"
    fake_tms.seed_ndr(ndr_id="NDR_S20_EXT", awb=ext_awb)
    fake_tms.enqueue_fault(
        "POST",
        f"/v1/shipments/{ext_awb}/payment-mode",
        FaultAction(
            status_code=200,
            commit_before_fault=True,
            body={
                "awb": ext_awb,
                "status": "NDR",
                "payment_mode": "PREPAID_PENDING",
                "payment_link": "http://bad.dellivery.example/ext-pay",
                "opted_out": False,
                "address": {"line1": "108, Civil Lines", "city": "Mumbai", "pincode": "400013"},
            },
        ),
    )
    ext_unsafe_shipment_body = {
        "awb": ext_awb,
        "status": "NDR",
        "payment_mode": "PREPAID_PENDING",
        "cod_amount": 399,
        "payment_link": "http://bad.dellivery.example/ext-pay",
        "opted_out": False,
        "next_attempt": None,
        "address": {"line1": "108, Civil Lines", "city": "Mumbai", "pincode": "400013"},
        "timeline": [
            {
                "at": "2026-12-24T06:35:00.000Z",
                "event": "PAYMENT_LINK_SENT",
                "detail": "http://bad.dellivery.example/ext-pay",
            }
        ],
    }
    # First GET during initial _handle_invalid_payment_link_outcome, second GET during manual reconcile
    fake_tms.enqueue_fault(
        "GET", f"/v1/shipments/{ext_awb}", FaultAction(status_code=200, body=ext_unsafe_shipment_body)
    )
    fake_tms.enqueue_fault(
        "GET", f"/v1/shipments/{ext_awb}", FaultAction(status_code=200, body=ext_unsafe_shipment_body)
    )

    tms_client, hc = _make_fake_tms_client(fake_tms)
    app = _mount_test_app(db_session_factory, tms_client)
    headers = {"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_A_KEY}

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api:
        await api.post("/api/ndr/poll", headers=headers)

        # Case 1: Initial TMS POST returned unsafe link & GET shows no external flip yet
        for idx, bad_link in enumerate(invalid_links):
            awb = f"DLV_S20_BAD_{idx}"
            resp = await api.post("/api/recovery/prepaid", headers=headers, json={"awb": awb})
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value
            assert data["last_error_code"] == "INVALID_PAYMENT_LINK"
            assert data["reconciliation_outcome"] == "UNSAFE_PAYMENT_LINK"
            assert data["payment_link"] is None
            assert data["response_payload"] is None
            assert bad_link not in resp.text

            async with db_session_factory() as session:
                ship = (
                    await session.execute(select(Shipment).where(Shipment.awb == awb))
                ).scalar_one()
                assert ship.payment_link is None
                assert ship.payment_mode == "COD"

        # Case 2: External TMS flipped to PREPAID_PENDING with unsafe link
        ext_resp = await api.post(
            "/api/recovery/prepaid", headers=headers, json={"awb": ext_awb}
        )
        assert ext_resp.status_code == 200
        ext_data = ext_resp.json()
        op_id = ext_data["id"]
        assert ext_data["status"] == OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value
        assert ext_data["last_error_code"] == "INVALID_PAYMENT_LINK"
        assert ext_data["reconciliation_outcome"] == "EXTERNAL_MUTATION_CONFIRMED_UNSAFE_LINK"
        assert ext_data["payment_link"] is None
        assert ext_data["response_payload"] is None

        post_count_before_reconcile = len(
            [
                r
                for r in fake_tms.request_log
                if r["method"] == "POST" and r["path"] == f"/v1/shipments/{ext_awb}/payment-mode"
            ]
        )
        assert post_count_before_reconcile == 1

        # Reconcile while GET still returns unsafe link -> stays unresolved, ZERO POST replays
        rec1 = await api.post(
            f"/api/recovery/operations/{op_id}/reconcile", headers=headers
        )
        assert rec1.status_code == 200
        rec1_data = rec1.json()
        assert rec1_data["status"] == OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value
        assert rec1_data["reconciliation_outcome"] == "EXTERNAL_MUTATION_CONFIRMED_UNSAFE_LINK"
        assert rec1_data["payment_link"] is None

        # Duplicate prepaid submit returns unresolved op with zero additional POST calls
        dup_resp = await api.post(
            "/api/recovery/prepaid", headers=headers, json={"awb": ext_awb}
        )
        assert dup_resp.status_code == 200
        assert dup_resp.json()["id"] == op_id
        assert dup_resp.json()["payment_link"] is None

        post_count_mid = len(
            [
                r
                for r in fake_tms.request_log
                if r["method"] == "POST" and r["path"] == f"/v1/shipments/{ext_awb}/payment-mode"
            ]
        )
        assert post_count_mid == 1

        # Now GET fault queue is empty so fake_tms returns committed valid https:// link -> SUCCEEDED with 0 replays
        rec2 = await api.post(
            f"/api/recovery/operations/{op_id}/reconcile", headers=headers
        )
        assert rec2.status_code == 200
        rec2_data = rec2.json()
        assert rec2_data["status"] == OperationStatus.SUCCEEDED.value
        assert rec2_data["reconciliation_outcome"] == "TIMELINE_MATCHED"
        assert rec2_data["payment_link"] == f"https://pay.dellivery.example/{ext_awb}"

        post_count_final = len(
            [
                r
                for r in fake_tms.request_log
                if r["method"] == "POST" and r["path"] == f"/v1/shipments/{ext_awb}/payment-mode"
            ]
        )
        assert post_count_final == 1


def test_sec020_legacy_unsafe_payment_link_never_exposed_by_serializer() -> None:
    """Response serializer strips invalid links even if present in legacy rows or JSONB."""
    now = datetime.now(timezone.utc)
    resp = TmsOperationResponse.model_validate(
        {
            "id": uuid4(),
            "shipment_id": uuid4(),
            "ndr_case_id": None,
            "awb": "DLV_LEGACY",
            "operation_type": "payment_mode",
            "status": OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value,
            "idempotency_key": "prq-legacy-1",
            "attempt_count": 1,
            "payment_link": "javascript:alert(1)",
            "last_error_code": "INVALID_PAYMENT_LINK",
            "last_error_message": None,
            "reconciliation_outcome": None,
            "reconciled_at": None,
            "started_at": now,
            "completed_at": None,
            "created_at": now,
            "updated_at": now,
            "request_payload": {"mode": "prepaid"},
            "response_payload": {"payment_link": "http://bad.example/p", "payment_mode": "PREPAID_PENDING"},
        }
    )
    assert resp.payment_link is None
    assert resp.response_payload == {"payment_link": None, "payment_mode": "PREPAID_PENDING"}


async def test_local_db_commit_failure_after_tms_success_reconciles_without_replay(
    db_session_factory,
) -> None:
    """Phase 1 Stage 3.6: DB commit failure after TMS POST must not fake SUCCEEDED or replay."""
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    await _seed_local_ndr(
        db_session_factory,
        fake_tms,
        ndr_id="NDR_DBFAIL",
        awb="DLV_DBFAIL",
        reason_code="CUSTOMER_NOT_REACHABLE",
    )
    tms_client, hc = _make_fake_tms_client(fake_tms)
    app = _mount_test_app(db_session_factory, tms_client)

    fail_next_third_commit = True

    async def failing_commit_db() -> AsyncIterator[AsyncSession]:
        nonlocal fail_next_third_commit
        async with db_session_factory() as session:
            orig_commit = session.commit
            commit_calls = 0

            async def wrapped_commit() -> None:
                nonlocal commit_calls, fail_next_third_commit
                commit_calls += 1
                # Commit 1 = create PENDING, Commit 2 = claim IN_PROGRESS, Commit 3 = persist outcome
                if fail_next_third_commit and commit_calls == 3:
                    fail_next_third_commit = False
                    await session.rollback()
                    raise OperationalError("COMMIT", {}, Exception("Simulated PostgreSQL commit loss"))
                await orig_commit()

            session.commit = wrapped_commit  # type: ignore[method-assign]
            yield session

    app.dependency_overrides[get_db_session] = failing_commit_db
    headers = {"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_A_KEY}
    payload = {"awb": "DLV_DBFAIL", "date": "2026-12-25", "slot": "afternoon"}

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://testserver",
    ) as api:
        # 1. Request succeeds externally on TMS, then DB commit #3 drops
        r1 = await api.post("/api/recovery/reattempt", headers=headers, json=payload)
        assert r1.status_code == 500

        # TMS DID receive the external mutation exactly once
        post_calls_after_crash = [
            r
            for r in fake_tms.request_log
            if r["method"] == "POST" and r["path"] == "/v1/shipments/DLV_DBFAIL/reattempt"
        ]
        assert len(post_calls_after_crash) == 1
        assert fake_tms.shipments["DLV_DBFAIL"]["status"] == "REATTEMPT_SCHEDULED"

        # 2. Local DB operation is NOT falsely SUCCEEDED; shipment stays NDR
        async with db_session_factory() as session:
            op = (
                await session.execute(
                    select(TmsOperation).where(TmsOperation.awb == "DLV_DBFAIL")
                )
            ).scalar_one()
            assert op.status == OperationStatus.IN_PROGRESS.value
            assert op.completed_at is None
            assert op.reconciled_at is None
            op_id = op.id

            ship = (
                await session.execute(
                    select(Shipment).where(Shipment.awb == "DLV_DBFAIL")
                )
            ).scalar_one()
            assert ship.delivery_status == "NDR"
            assert ship.next_attempt_date is None

        # Restore normal DB dependency for subsequent calls
        async def normal_db() -> AsyncIterator[AsyncSession]:
            async with db_session_factory() as session:
                yield session

        app.dependency_overrides[get_db_session] = normal_db

        # 3. Duplicate caller returns existing IN_PROGRESS op with ZERO extra TMS POSTs
        r_dup = await api.post("/api/recovery/reattempt", headers=headers, json=payload)
        assert r_dup.status_code == 200
        assert r_dup.json()["id"] == str(op_id)
        assert r_dup.json()["status"] == OperationStatus.IN_PROGRESS.value
        assert (
            len(
                [
                    r
                    for r in fake_tms.request_log
                    if r["method"] == "POST" and r["path"] == "/v1/shipments/DLV_DBFAIL/reattempt"
                ]
            )
            == 1
        )

        # Immediate reconcile is blocked (< 120s stale window)
        r_early = await api.post(
            f"/api/recovery/operations/{op_id}/reconcile", headers=headers
        )
        assert r_early.status_code == 409

        # 4. After >= 120s stale threshold, reconcile checks GET /v1/shipments/DLV_DBFAIL & recovers cleanly
        async with db_session_factory() as session:
            await session.execute(
                text(
                    "UPDATE tms_operations SET started_at = :old_ts WHERE id = :oid"
                ),
                {
                    "old_ts": datetime.now(timezone.utc) - timedelta(seconds=180),
                    "oid": op_id,
                },
            )
            await session.commit()

        r_rec = await api.post(
            f"/api/recovery/operations/{op_id}/reconcile", headers=headers
        )
        assert r_rec.status_code == 200
        rec_data = r_rec.json()
        assert rec_data["status"] == OperationStatus.SUCCEEDED.value
        assert rec_data["reconciliation_outcome"] == "TIMELINE_MATCHED"

        # Zero duplicate POST mutations across entire recovery lifecycle
        assert (
            len(
                [
                    r
                    for r in fake_tms.request_log
                    if r["method"] == "POST" and r["path"] == "/v1/shipments/DLV_DBFAIL/reattempt"
                ]
            )
            == 1
        )

        async with db_session_factory() as session:
            ship = (
                await session.execute(
                    select(Shipment).where(Shipment.awb == "DLV_DBFAIL")
                )
            ).scalar_one()
            assert ship.delivery_status == "REATTEMPT_SCHEDULED"
            assert ship.next_attempt_date == "2026-12-25"
            assert ship.next_attempt_slot == "afternoon"


async def test_ndr_status_syncs_without_ndr_case_id_for_all_recovery_actions(
    db_session_factory,
) -> None:
    """Missing ndr_case_id must still sync ndr_cases.ndr_status cleanly after TMS success."""
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    specs = [
        ("NDR_NS_RE", "DLV_NS_RE", "FUTURE_DELIVERY_REQUESTED"),
        ("NDR_NS_AD", "DLV_NS_AD", "ADDRESS_ISSUE"),
        ("NDR_NS_PP", "DLV_NS_PP", "COD_NOT_READY"),
        ("NDR_NS_OO", "DLV_NS_OO", "CUSTOMER_NOT_REACHABLE"),
        ("NDR_NS_RT", "DLV_NS_RT", "CUSTOMER_REFUSED"),
        ("NDR_NS_SQ", "DLV_NS_SQ", "ADDRESS_ISSUE"),
    ]
    for ndr_id, awb, reason in specs:
        fake_tms.seed_ndr(ndr_id=ndr_id, awb=awb, reason_code=reason)
        if awb == "DLV_NS_OO":
            next(n for n in fake_tms.ndrs if n["ndr_id"] == ndr_id)["customer"]["phone"] = (
                "9876500001"
            )
    service = NdrIngestionService()
    async with db_session_factory() as session:
        await service.ingest_items(
            session,
            tms_key_hash=hash_api_key(TENANT_A_KEY),
            items=[NdrEventItem.model_validate(n) for n in fake_tms.ndrs],
            source="polling",
        )

    tms_client, hc = _make_fake_tms_client(fake_tms)
    app = _mount_test_app(db_session_factory, tms_client)
    headers = {"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_A_KEY}

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api:
        # Execute each action WITHOUT ndr_case_id
        r_re = await api.post(
            "/api/recovery/reattempt",
            headers=headers,
            json={"awb": "DLV_NS_RE", "date": "2026-12-25", "slot": "afternoon"},
        )
        assert r_re.status_code == 200 and r_re.json()["ndr_case_id"] is None

        r_ad = await api.post(
            "/api/recovery/address",
            headers=headers,
            json={
                "awb": "DLV_NS_AD",
                "line1": "Flat 401, Block B, Lakeview",
                "landmark": "Metro Station",
                "pincode": "560038",
            },
        )
        assert r_ad.status_code == 200 and r_ad.json()["ndr_case_id"] is None

        r_pp = await api.post(
            "/api/recovery/prepaid",
            headers=headers,
            json={"awb": "DLV_NS_PP"},
        )
        assert r_pp.status_code == 200 and r_pp.json()["ndr_case_id"] is None

        r_oo = await api.post(
            "/api/recovery/opt-out",
            headers=headers,
            json={"awb": "DLV_NS_OO"},
        )
        assert r_oo.status_code == 200 and r_oo.json()["ndr_case_id"] is None

        r_rt = await api.post(
            "/api/recovery/rto",
            headers=headers,
            json={"awb": "DLV_NS_RT", "reason": "Customer refused parcel"},
        )
        assert r_rt.status_code == 200 and r_rt.json()["ndr_case_id"] is None

        # Sequential recovery on same shipment without ndr_case_id:
        # address -> stays "open", prepaid -> "prepaid_pending", reattempt -> "reattempt_scheduled"
        seq_ad = await api.post(
            "/api/recovery/address",
            headers=headers,
            json={
                "awb": "DLV_NS_SQ",
                "line1": "Flat 10, Green Park",
                "landmark": "City Gate",
                "pincode": "560038",
            },
        )
        assert seq_ad.status_code == 200
        async with db_session_factory() as session:
            seq_status = (
                await session.execute(
                    select(NdrCase.ndr_status).where(NdrCase.ndr_id == "NDR_NS_SQ")
                )
            ).scalar_one()
            assert seq_status == "open"

        seq_pp = await api.post(
            "/api/recovery/prepaid", headers=headers, json={"awb": "DLV_NS_SQ"}
        )
        assert seq_pp.status_code == 200
        async with db_session_factory() as session:
            seq_status = (
                await session.execute(
                    select(NdrCase.ndr_status).where(NdrCase.ndr_id == "NDR_NS_SQ")
                )
            ).scalar_one()
            assert seq_status == "prepaid_pending"

        seq_re = await api.post(
            "/api/recovery/reattempt",
            headers=headers,
            json={"awb": "DLV_NS_SQ", "date": "2026-12-26", "slot": "morning"},
        )
        assert seq_re.status_code == 200

    async with db_session_factory() as session:
        rows = dict(
            (
                await session.execute(
                    select(NdrCase.ndr_id, NdrCase.ndr_status).where(
                        NdrCase.tms_key_hash == hash_api_key(TENANT_A_KEY),
                        NdrCase.ndr_id.in_(
                            [
                                "NDR_NS_RE",
                                "NDR_NS_AD",
                                "NDR_NS_PP",
                                "NDR_NS_OO",
                                "NDR_NS_RT",
                                "NDR_NS_SQ",
                            ]
                        ),
                    )
                )
            ).all()
        )
        assert rows == {
            "NDR_NS_RE": "reattempt_scheduled",
            "NDR_NS_AD": "open",
            "NDR_NS_PP": "prepaid_pending",
            "NDR_NS_OO": "opted_out",
            "NDR_NS_RT": "rto_confirmed",
            "NDR_NS_SQ": "reattempt_scheduled",
        }


async def test_ndr_status_unchanged_for_unconfirmed_states_and_isolated_from_unrelated_ndrs(
    db_session_factory,
) -> None:
    """Unconfirmed ops keep NDR open; recovery updates only matching tenant's active NDR."""
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY, TENANT_B_KEY})
    for ndr_id, awb in [
        ("NDR_UNC_FAIL", "DLV_UNC_FAIL"),
        ("NDR_UNC_TIMEOUT", "DLV_UNC_TIMEOUT"),
        ("NDR_UNC_LINK", "DLV_UNC_LINK"),
        ("NDR_ISO_A", "DLV_ISO_SAME"),
        ("NDR_OTHER_A", "DLV_OTHER_A"),
    ]:
        await _seed_local_ndr(
            db_session_factory,
            fake_tms,
            api_key=TENANT_A_KEY,
            ndr_id=ndr_id,
            awb=awb,
        )

    # Tenant B shares the exact same AWB DLV_ISO_SAME
    await _seed_local_ndr(
        db_session_factory,
        fake_tms,
        api_key=TENANT_B_KEY,
        ndr_id="NDR_ISO_B",
        awb="DLV_ISO_SAME",
    )

    # Same shipment DLV_MULTI in Tenant A has historical closed NDR + newer active open NDR
    await _seed_local_ndr(
        db_session_factory,
        fake_tms,
        api_key=TENANT_A_KEY,
        ndr_id="NDR_ACT_MULTI",
        awb="DLV_MULTI",
    )
    tenant_a_hash = hash_api_key(TENANT_A_KEY)
    async with db_session_factory() as session:
        ship_multi_id = (
            await session.execute(
                select(Shipment.id).where(
                    Shipment.tms_key_hash == tenant_a_hash,
                    Shipment.awb == "DLV_MULTI",
                )
            )
        ).scalar_one()
        session.add(
            NdrCase(
                shipment_id=ship_multi_id,
                tms_key_hash=tenant_a_hash,
                ndr_id="NDR_HIST_MULTI",
                awb="DLV_MULTI",
                reason_code="CUSTOMER_NOT_REACHABLE",
                courier_remark="Earlier closed attempt",
                attempt_no=1,
                attempted_at=datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc),
                preferred_language="en",
                ndr_status="closed",
                ingestion_source="polling",
            )
        )
        await session.commit()

    # Faults: verified pre-mutation 422 (BAD_DATE) -> FAILED; timeout -> UNKNOWN; unsafe payment link -> UNKNOWN
    fake_tms.enqueue_fault(
        "POST",
        "/v1/shipments/DLV_UNC_FAIL/reattempt",
        FaultAction(status_code=422, body={"error": {"code": "BAD_DATE", "message": "Invalid date"}}),
    )
    for _ in range(3):
        fake_tms.enqueue_fault(
            "POST",
            "/v1/shipments/DLV_UNC_TIMEOUT/reattempt",
            FaultAction(raise_exc=httpx.ReadTimeout),
        )
    fake_tms.enqueue_fault(
        "POST",
        "/v1/shipments/DLV_UNC_LINK/payment-mode",
        FaultAction(
            status_code=200,
            commit_before_fault=False,
            body={
                "awb": "DLV_UNC_LINK",
                "status": "NDR",
                "payment_mode": "PREPAID_PENDING",
                "payment_link": "http://insecure.example/pay",
                "opted_out": False,
                "address": {"line1": "108, Civil Lines", "city": "Bengaluru", "pincode": "560038"},
            },
        ),
    )

    tms_client, hc = _make_fake_tms_client(fake_tms)
    app = _mount_test_app(db_session_factory, tms_client)
    headers_a = {"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_A_KEY}

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api:
        r_fail = await api.post(
            "/api/recovery/reattempt",
            headers=headers_a,
            json={"awb": "DLV_UNC_FAIL", "date": "2026-12-25", "slot": "afternoon"},
        )
        assert r_fail.status_code == 200 and r_fail.json()["status"] == "FAILED"

        r_timeout = await api.post(
            "/api/recovery/reattempt",
            headers=headers_a,
            json={"awb": "DLV_UNC_TIMEOUT", "date": "2026-12-25", "slot": "evening"},
        )
        assert (
            r_timeout.status_code == 200
            and r_timeout.json()["status"] == "UNKNOWN_PENDING_RECONCILIATION"
        )
        timeout_op_id = r_timeout.json()["id"]

        r_link = await api.post(
            "/api/recovery/prepaid",
            headers=headers_a,
            json={"awb": "DLV_UNC_LINK"},
        )
        assert (
            r_link.status_code == 200
            and r_link.json()["status"] == "UNKNOWN_PENDING_RECONCILIATION"
        )

        # Simulate stale IN_PROGRESS op as well
        async with db_session_factory() as session:
            ship_other_id = (
                await session.execute(
                    select(Shipment.id).where(
                        Shipment.tms_key_hash == tenant_a_hash,
                        Shipment.awb == "DLV_OTHER_A",
                    )
                )
            ).scalar_one()
            session.add(
                TmsOperation(
                    tms_key_hash=tenant_a_hash,
                    shipment_id=ship_other_id,
                    awb="DLV_OTHER_A",
                    ndr_case_id=None,
                    operation_type="reattempt",
                    status=OperationStatus.IN_PROGRESS.value,
                    idempotency_key="prq-inprog-ndr-check",
                    request_fingerprint="fp-inprog-check",
                    request_payload={"date": "2026-12-25", "slot": "morning", "note": ""},
                    attempt_count=1,
                    started_at=datetime.now(timezone.utc),
                )
            )
            await session.commit()

        # Verify ALL unconfirmed NDRs stay "open"
        async with db_session_factory() as session:
            unconfirmed_rows = dict(
                (
                    await session.execute(
                        select(NdrCase.ndr_id, NdrCase.ndr_status).where(
                            NdrCase.ndr_id.in_(
                                [
                                    "NDR_UNC_FAIL",
                                    "NDR_UNC_TIMEOUT",
                                    "NDR_UNC_LINK",
                                    "NDR_OTHER_A",
                                ]
                            )
                        )
                    )
                ).all()
            )
            assert unconfirmed_rows == {
                "NDR_UNC_FAIL": "open",
                "NDR_UNC_TIMEOUT": "open",
                "NDR_UNC_LINK": "open",
                "NDR_OTHER_A": "open",
            }

        # Reconcile timed-out op to SUCCEEDED -> NOW its NDR flips to reattempt_scheduled
        r_rec = await api.post(
            f"/api/recovery/operations/{timeout_op_id}/reconcile",
            headers=headers_a,
        )
        assert r_rec.status_code == 200 and r_rec.json()["status"] == "SUCCEEDED"

        # Tenant isolation & multi-NDR check without ndr_case_id
        r_iso = await api.post(
            "/api/recovery/reattempt",
            headers=headers_a,
            json={"awb": "DLV_ISO_SAME", "date": "2026-12-25", "slot": "morning"},
        )
        assert r_iso.status_code == 200 and r_iso.json()["status"] == "SUCCEEDED"

        r_multi = await api.post(
            "/api/recovery/reattempt",
            headers=headers_a,
            json={"awb": "DLV_MULTI", "date": "2026-12-26", "slot": "afternoon"},
        )
        assert r_multi.status_code == 200 and r_multi.json()["status"] == "SUCCEEDED"

    async with db_session_factory() as session:
        final_rows = dict(
            (
                await session.execute(
                    select(NdrCase.ndr_id, NdrCase.ndr_status).where(
                        NdrCase.ndr_id.in_(
                            [
                                "NDR_UNC_FAIL",
                                "NDR_UNC_TIMEOUT",
                                "NDR_UNC_LINK",
                                "NDR_OTHER_A",
                                "NDR_ISO_A",
                                "NDR_ISO_B",
                                "NDR_ACT_MULTI",
                                "NDR_HIST_MULTI",
                            ]
                        )
                    )
                )
            ).all()
        )
        assert final_rows == {
            "NDR_UNC_FAIL": "open",
            "NDR_UNC_TIMEOUT": "reattempt_scheduled",
            "NDR_UNC_LINK": "open",
            "NDR_OTHER_A": "open",
            "NDR_ISO_A": "reattempt_scheduled",
            "NDR_ISO_B": "open",
            "NDR_ACT_MULTI": "reattempt_scheduled",
            "NDR_HIST_MULTI": "closed",
        }
