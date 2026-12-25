"""Offline integration tests for Stage 2 Operations Dashboard summary endpoint."""

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import asyncpg
import httpx
import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import create_engine_and_sessionmaker, get_db_session
from app.features.ndr.ingestion import NdrIngestionService
from app.features.ndr.models import NdrCase, Shipment
from app.features.recovery.models import TmsOperation
from app.features.recovery.state_machine import OperationStatus
from app.integrations.dellivery_tms import (
    DelliveryTMSClient,
    NdrEventItem,
    PerKeyRateLimiterRegistry,
)
from app.main import create_app
from app.shared.dependencies import get_tms_client
from app.shared.security import hash_api_key
from tests.fakes.fake_tms import FakeDelliveryTMSTransport

BACKEND_DIR = Path(__file__).resolve().parents[1]
TENANT_A_KEY = "tms_dash_tenant_a_0001"
TENANT_B_KEY = "tms_dash_tenant_b_0002"
OPS_TEST_KEY = "ops_test_secret_dash_001"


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
def dashboard_migrated_db_url() -> str:
    test_url = _build_test_db_url()
    asyncio.run(_ensure_test_database(test_url))
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", test_url)
    alembic_command.upgrade(cfg, "head")
    return test_url


@pytest.fixture()
async def db_session_factory(dashboard_migrated_db_url: str):
    engine, session_factory = create_engine_and_sessionmaker(dashboard_migrated_db_url)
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


def _mount_test_app(
    session_factory,
    *,
    settings_override: Settings | None = None,
):
    fake_tms = FakeDelliveryTMSTransport()
    hc = httpx.AsyncClient(
        base_url="https://d2fx6o52qv8n2b.cloudfront.net",
        transport=fake_tms,
        timeout=5.0,
    )
    tms_client = DelliveryTMSClient(
        base_url="https://d2fx6o52qv8n2b.cloudfront.net",
        default_api_key=TENANT_A_KEY,
        rate_limiter=PerKeyRateLimiterRegistry(rpm_limit=100, window_seconds=60.0),
        http_client=hc,
    )

    app = create_app()

    async def override_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    effective_settings = settings_override or Settings(
        ops_api_key=SecretStr(OPS_TEST_KEY),
        dellivery_tms_api_key=SecretStr(TENANT_A_KEY),
    )

    app.dependency_overrides[get_settings] = lambda: effective_settings
    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_tms_client] = lambda: tms_client
    return app, fake_tms, hc


async def _seed_tenant_dataset(
    session_factory,
    *,
    raw_api_key: str,
    prefix: str,
    ndr_specs: list[tuple[str, str, int]],
    op_specs: list[tuple[str, str, int]],
) -> None:
    """Seed shipments, NDR cases, and recovery operations directly into PostgreSQL."""
    tenant_hash = hash_api_key(raw_api_key)
    base_time = datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc)
    fake_seed = FakeDelliveryTMSTransport()
    ingestion = NdrIngestionService()

    items: list[NdrEventItem] = []
    for idx, (reason_code, ndr_status, minutes_offset) in enumerate(ndr_specs):
        awb = f"{prefix}AWB{idx:03d}"
        ndr_id = f"{prefix}NDR{idx:03d}"
        fake_seed.seed_ndr(
            ndr_id=ndr_id,
            awb=awb,
            reason_code=reason_code,
            preferred_language="hi" if idx % 2 == 0 else "en",
            city="Bengaluru",
            pincode="560038",
        )
        raw_item = fake_seed.ndrs[-1]
        raw_item["attempted_at"] = (
            base_time + timedelta(minutes=minutes_offset)
        ).isoformat()
        raw_item["status"] = ndr_status
        items.append(NdrEventItem.model_validate(raw_item))

    async with session_factory() as session:
        await ingestion.ingest_items(
            session,
            tms_key_hash=tenant_hash,
            items=items,
            source="polling",
        )

        # Ensure desired test statuses and timestamps are persisted accurately
        ndr_rows = list(
            (
                await session.scalars(
                    select(NdrCase)
                    .where(NdrCase.tms_key_hash == tenant_hash)
                    .order_by(NdrCase.ndr_id.asc())
                )
            ).all()
        )
        shipments_by_id = {
            s.id: s
            for s in (
                await session.scalars(
                    select(Shipment).where(Shipment.tms_key_hash == tenant_hash)
                )
            ).all()
        }

        for idx, ndr in enumerate(ndr_rows):
            _, ndr_status, minutes_offset = ndr_specs[idx]
            ndr.ndr_status = ndr_status
            ndr.attempted_at = base_time + timedelta(minutes=minutes_offset)

        for op_idx, (op_type, op_status, minutes_offset) in enumerate(op_specs):
            target_ndr = ndr_rows[op_idx % len(ndr_rows)]
            target_shipment = shipments_by_id[target_ndr.shipment_id]
            ts = base_time + timedelta(minutes=minutes_offset)
            op = TmsOperation(
                id=uuid4(),
                tms_key_hash=tenant_hash,
                shipment_id=target_shipment.id,
                awb=target_shipment.awb,
                ndr_case_id=target_ndr.id,
                operation_type=op_type,
                status=op_status,
                idempotency_key=f"{prefix}-idem-{op_idx:03d}",
                request_fingerprint=hash_api_key(f"{prefix}-fp-{op_idx:03d}"),
                request_payload={"sanitized": True},
                response_payload=None,
                attempt_count=1 + (op_idx % 2),
                reconciliation_outcome=(
                    "tms_confirmed"
                    if op_status == OperationStatus.SUCCEEDED.value
                    else None
                ),
                started_at=ts,
                updated_at=ts,
                created_at=ts,
            )
            session.add(op)

        await session.commit()


async def test_dashboard_summary_empty_tenant_dataset(db_session_factory) -> None:
    app, fake_tms, hc = _mount_test_app(db_session_factory)
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(
                "/api/dashboard/summary",
                headers={"X-Ops-API-Key": OPS_TEST_KEY},
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["ndr_summary"] == {
            "total_cases": 0,
            "open_cases": 0,
            "active_recovery_cases": 0,
            "terminal_cases": 0,
        }
        assert body["ndr_by_status"] == []
        assert body["ndr_by_reason"] == []
        assert body["recovery_summary"] == {
            "total_operations": 0,
            "succeeded_operations": 0,
            "failed_operations": 0,
            "unknown_pending_reconciliation_operations": 0,
            "in_progress_operations": 0,
            "pending_operations": 0,
            "reconciling_operations": 0,
            "cancelled_operations": 0,
        }
        assert len(body["recovery_by_status"]) == 7
        assert all(item["count"] == 0 for item in body["recovery_by_status"])
        assert body["recovery_by_type"] == []
        assert body["recent_ndrs"] == []
        assert body["recent_operations"] == []
        assert "generated_at" in body
        assert fake_tms.request_log == []
    finally:
        await hc.aclose()


async def test_dashboard_summary_aggregates_statuses_reasons_and_isolates_tenants(
    db_session_factory,
) -> None:
    await _seed_tenant_dataset(
        db_session_factory,
        raw_api_key=TENANT_A_KEY,
        prefix="TA",
        ndr_specs=[
            ("CUSTOMER_NOT_REACHABLE", "open", 10),
            ("CUSTOMER_NOT_REACHABLE", "open", 20),
            ("ADDRESS_ISSUE", "open", 30),
            ("FUTURE_DELIVERY_REQUESTED", "reattempt_scheduled", 40),
            ("COD_NOT_READY", "prepaid_pending", 50),
            ("CUSTOMER_REFUSED", "rto_confirmed", 60),
            ("CUSTOMER_NOT_REACHABLE", "opted_out", 70),
        ],
        op_specs=[
            ("reattempt", OperationStatus.SUCCEEDED.value, 100),
            ("address", OperationStatus.SUCCEEDED.value, 110),
            ("payment_mode", OperationStatus.FAILED.value, 120),
            (
                "payment_mode",
                OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value,
                130,
            ),
            ("reattempt", OperationStatus.IN_PROGRESS.value, 140),
            ("rto", OperationStatus.RECONCILING.value, 150),
            ("opt_out", OperationStatus.PENDING.value, 160),
            ("rto", OperationStatus.CANCELLED.value, 170),
        ],
    )
    await _seed_tenant_dataset(
        db_session_factory,
        raw_api_key=TENANT_B_KEY,
        prefix="TB",
        ndr_specs=[
            ("ADDRESS_ISSUE", "closed", 200),
            ("CUSTOMER_REFUSED", "open", 210),
        ],
        op_specs=[
            ("rto", OperationStatus.SUCCEEDED.value, 220),
        ],
    )

    app, fake_tms, hc = _mount_test_app(db_session_factory)
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp_a = await client.get(
                "/api/dashboard/summary?recent_limit=5",
                headers={
                    "X-Ops-API-Key": OPS_TEST_KEY,
                    "X-TMS-API-Key": TENANT_A_KEY,
                },
            )
            resp_b = await client.get(
                "/api/dashboard/summary",
                headers={
                    "X-Ops-API-Key": OPS_TEST_KEY,
                    "X-TMS-API-Key": TENANT_B_KEY,
                },
            )

        assert resp_a.status_code == 200
        body_a = resp_a.json()
        assert body_a["ndr_summary"] == {
            "total_cases": 7,
            "open_cases": 3,
            "active_recovery_cases": 2,
            "terminal_cases": 2,
        }
        assert body_a["ndr_by_reason"] == [
            {"reason_code": "CUSTOMER_NOT_REACHABLE", "count": 3},
            {"reason_code": "ADDRESS_ISSUE", "count": 1},
            {"reason_code": "COD_NOT_READY", "count": 1},
            {"reason_code": "CUSTOMER_REFUSED", "count": 1},
            {"reason_code": "FUTURE_DELIVERY_REQUESTED", "count": 1},
        ]
        assert body_a["recovery_summary"] == {
            "total_operations": 8,
            "succeeded_operations": 2,
            "failed_operations": 1,
            "unknown_pending_reconciliation_operations": 1,
            "in_progress_operations": 1,
            "pending_operations": 1,
            "reconciling_operations": 1,
            "cancelled_operations": 1,
        }
        by_type = {row["operation_type"]: row for row in body_a["recovery_by_type"]}
        assert by_type["reattempt"]["total"] == 2
        assert by_type["reattempt"]["succeeded"] == 1
        assert by_type["reattempt"]["in_progress"] == 1
        assert by_type["payment_mode"]["failed"] == 1
        assert by_type["payment_mode"]["unknown_pending_reconciliation"] == 1

        assert len(body_a["recent_ndrs"]) == 5
        assert [row["awb"] for row in body_a["recent_ndrs"]] == [
            "TAAWB006",
            "TAAWB005",
            "TAAWB004",
            "TAAWB003",
            "TAAWB002",
        ]
        assert len(body_a["recent_operations"]) == 5
        assert [row["status"] for row in body_a["recent_operations"]] == [
            OperationStatus.CANCELLED.value,
            OperationStatus.PENDING.value,
            OperationStatus.RECONCILING.value,
            OperationStatus.IN_PROGRESS.value,
            OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value,
        ]
        serialized_a = resp_a.text
        assert "TBAWB" not in serialized_a
        assert "Masked Test Customer" not in serialized_a
        assert TENANT_A_KEY not in serialized_a
        assert hash_api_key(TENANT_A_KEY) not in serialized_a

        assert resp_b.status_code == 200
        body_b = resp_b.json()
        assert body_b["ndr_summary"] == {
            "total_cases": 2,
            "open_cases": 1,
            "active_recovery_cases": 0,
            "terminal_cases": 1,
        }
        assert body_b["recovery_summary"]["total_operations"] == 1
        assert body_b["recovery_summary"]["succeeded_operations"] == 1
        assert fake_tms.request_log == []
    finally:
        await hc.aclose()


async def test_dashboard_summary_auth_fail_closed(db_session_factory) -> None:
    app, _, hc = _mount_test_app(db_session_factory)
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            no_key = await client.get("/api/dashboard/summary")
            bad_key = await client.get(
                "/api/dashboard/summary",
                headers={"X-Ops-API-Key": "wrong_secret"},
            )
            query_key = await client.get(
                f"/api/dashboard/summary?ops_api_key={OPS_TEST_KEY}"
            )
        assert no_key.status_code == 401
        assert bad_key.status_code == 401
        assert query_key.status_code == 401
    finally:
        await hc.aclose()

    unconfigured_app, _, hc2 = _mount_test_app(
        db_session_factory,
        settings_override=Settings(
            ops_api_key=None,
            dellivery_tms_api_key=SecretStr(TENANT_A_KEY),
        ),
    )
    transport2 = httpx.ASGITransport(app=unconfigured_app)
    try:
        async with httpx.AsyncClient(transport=transport2, base_url="http://test") as client:
            unconfigured = await client.get(
                "/api/dashboard/summary",
                headers={"X-Ops-API-Key": OPS_TEST_KEY},
            )
        assert unconfigured.status_code == 503
    finally:
        await hc2.aclose()
