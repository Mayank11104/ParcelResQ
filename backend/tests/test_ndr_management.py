"""Offline integration tests for Stage 2 NDR Management.

Uses FakeDelliveryTMSTransport (never live Dellivery TMS) and an isolated
PostgreSQL test database (`parcelresq_test`) migrated via Alembic.
"""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import asyncpg
import httpx
import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import create_engine_and_sessionmaker, get_db_session
from app.features.ndr.ingestion import NdrIngestionService
from app.features.ndr.models import NdrCase, Shipment
from app.integrations.dellivery_tms import (
    DelliveryTMSClient,
    PerKeyRateLimiterRegistry,
)
from app.main import create_app
from app.shared.dependencies import TenantContext, get_tms_client
from app.shared.security import hash_api_key, mask_api_key
from tests.fakes.fake_tms import FakeDelliveryTMSTransport, FaultAction

BACKEND_DIR = Path(__file__).resolve().parents[1]
TENANT_A_KEY = "tms_tenant_a_key_0001"
TENANT_B_KEY = "tms_tenant_b_key_0002"


def _build_test_db_url() -> str:
    base_url = Settings().require_database_url()
    url = make_url(base_url)
    return url.set(database="parcelresq_test").render_as_string(hide_password=False)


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


def _run_alembic_upgrade(test_url: str) -> None:
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", test_url)
    alembic_command.downgrade(cfg, "base")
    alembic_command.upgrade(cfg, "head")


@pytest.fixture(scope="module")
def migrated_test_db_url() -> str:
    """Create isolated test DB and verify Alembic downgrade/upgrade head cleanly."""
    test_url = _build_test_db_url()
    asyncio.run(_ensure_test_database(test_url))
    _run_alembic_upgrade(test_url)
    return test_url


@pytest.fixture()
async def db_session_factory(migrated_test_db_url: str):
    engine, session_factory = create_engine_and_sessionmaker(migrated_test_db_url)
    async with session_factory() as session:
        await session.execute(text("TRUNCATE TABLE ndr_cases, shipments CASCADE"))
        await session.commit()
    try:
        yield session_factory
    finally:
        await engine.dispose()


def _make_fake_tms_client(fake_tms: FakeDelliveryTMSTransport) -> tuple[DelliveryTMSClient, httpx.AsyncClient]:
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
        max_retries=2,
        retry_base_seconds=0.01,
        retry_max_seconds=0.05,
        sleep_fn=fast_sleep,
        jitter_fn=lambda _lo, _hi: 0.0,
    )
    return client, hc


def _make_tenant(raw_key: str) -> TenantContext:
    from pydantic import SecretStr

    return TenantContext(
        tms_key_hash=hash_api_key(raw_key),
        masked_key=mask_api_key(raw_key),
        _api_key=SecretStr(raw_key),
    )


def _mount_test_app(
    session_factory,
    tms_client: DelliveryTMSClient,
):
    app = create_app()

    async def override_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_tms_client] = lambda: tms_client
    return app


async def test_migration_upgrade_created_expected_tables_and_constraints(
    db_session_factory,
) -> None:
    async with db_session_factory() as session:
        tables = (
            await session.execute(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                    "ORDER BY tablename"
                )
            )
        ).scalars().all()
        assert "shipments" in tables
        assert "ndr_cases" in tables
        assert "alembic_version" in tables

        constraints = (
            await session.execute(
                text(
                    "SELECT conname FROM pg_constraint "
                    "WHERE conname IN ('uq_shipments_tenant_awb', 'uq_ndr_cases_tenant_ndr_id')"
                )
            )
        ).scalars().all()
        assert set(constraints) == {
            "uq_shipments_tenant_awb",
            "uq_ndr_cases_tenant_ndr_id",
        }


async def test_multipage_polling_termination_and_dedup_on_rerun(
    db_session_factory,
) -> None:
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    for i in range(1, 121):
        fake_tms.seed_ndr(
            ndr_id=f"NDRPOLL{i:03d}",
            awb=f"DLVPOLL{i:03d}",
            reason_code="ADDRESS_ISSUE" if i % 2 == 0 else "CUSTOMER_NOT_REACHABLE",
            preferred_language="hi" if i % 3 == 0 else None,
        )

    tms_client, hc = _make_fake_tms_client(fake_tms)
    service = NdrIngestionService()
    tenant_a = _make_tenant(TENANT_A_KEY)

    async with hc:
        async with db_session_factory() as session:
            first_run = await service.poll_open_ndrs(
                session, tenant=tenant_a, tms_client=tms_client, per_page=50
            )
        assert first_run.fetched_count == 120
        assert first_run.created_count == 120
        assert first_run.updated_count == 0
        assert [r["query"]["page"] for r in fake_tms.request_log] == ["1", "2", "3"]

        # Rerunning polling must not create duplicate records
        async with db_session_factory() as session:
            second_run = await service.poll_open_ndrs(
                session, tenant=tenant_a, tms_client=tms_client, per_page=50
            )
        assert second_run.fetched_count == 120
        assert second_run.created_count == 0
        assert second_run.updated_count == 120


async def test_shared_ingestion_for_polling_and_repeated_webhook(
    db_session_factory,
) -> None:
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    fake_tms.seed_ndr(
        ndr_id="NDRSHARED001",
        awb="DLVSHARED001",
        reason_code="COD_NOT_READY",
        preferred_language="hinglish",
    )
    tms_client, hc = _make_fake_tms_client(fake_tms)
    app = _mount_test_app(db_session_factory, tms_client)

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api_client:
        headers = {"X-TMS-API-Key": TENANT_A_KEY}

        # 1. Webhook triggers defensive hydration via TMS GET endpoints -> shared ingestion
        wh1 = await api_client.post(
            "/api/webhooks/tms",
            headers=headers,
            json={"event": "ndr.created", "awb": "DLVSHARED001"},
        )
        assert wh1.status_code == 200
        wh1_body = wh1.json()
        assert wh1_body["accepted"] is True
        assert wh1_body["authenticity_verified"] is False
        assert wh1_body["hydrated_from_tms"] is True
        assert wh1_body["created_count"] == 1
        assert wh1_body["updated_count"] == 0

        # 2. Repeated webhook delivery updates cleanly without duplication
        wh2 = await api_client.post(
            "/api/webhooks/tms",
            headers=headers,
            json={"data": {"awb": "DLVSHARED001"}},
        )
        assert wh2.status_code == 200
        assert wh2.json()["created_count"] == 0
        assert wh2.json()["updated_count"] == 1

        # 3. Polling runs through the exact same ingestion service without duplicating
        poll_resp = await api_client.post("/api/ndr/poll", headers=headers)
        assert poll_resp.status_code == 200
        assert poll_resp.json()["created_count"] == 0
        assert poll_resp.json()["updated_count"] == 1

        list_resp = await api_client.get("/api/ndr", headers=headers)
        assert list_resp.status_code == 200
        assert list_resp.json()["total"] == 1
        assert list_resp.json()["items"][0]["ingestion_source"] == "webhook"


async def test_invalid_or_incomplete_webhook_payloads_rejected(
    db_session_factory,
) -> None:
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    tms_client, hc = _make_fake_tms_client(fake_tms)
    app = _mount_test_app(db_session_factory, tms_client)

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api_client:
        headers = {"X-TMS-API-Key": TENANT_A_KEY}

        for bad_payload in [{}, {"event": "ndr.created"}, {"awb": ""}, ["not", "dict"]]:
            resp = await api_client.post("/api/webhooks/tms", headers=headers, json=bad_payload)
            assert resp.status_code == 422

        # Unknown AWB that neither exists in TMS nor carries a valid full NDR event
        unknown = await api_client.post(
            "/api/webhooks/tms",
            headers=headers,
            json={"event": "ndr.created", "awb": "DLV_MISSING_999"},
        )
        assert unknown.status_code == 422


async def test_tenant_isolation_across_list_filter_and_detail(
    db_session_factory,
) -> None:
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY, TENANT_B_KEY})
    # Same AWB and NDR ID seeded under both tenants to test strict tenant scoping
    fake_tms.seed_ndr(
        ndr_id="NDR_SHARED_ID",
        awb="DLV_SHARED_AWB",
        reason_code="CUSTOMER_NOT_REACHABLE",
        preferred_language="en",
    )
    tms_client, hc = _make_fake_tms_client(fake_tms)
    app = _mount_test_app(db_session_factory, tms_client)

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api_client:
        # Poll for Tenant A only
        poll_a = await api_client.post(
            "/api/ndr/poll", headers={"X-TMS-API-Key": TENANT_A_KEY}
        )
        assert poll_a.status_code == 200
        assert poll_a.json()["created_count"] == 1

        list_a = await api_client.get(
            "/api/ndr", headers={"X-TMS-API-Key": TENANT_A_KEY}
        )
        assert list_a.status_code == 200
        assert list_a.json()["total"] == 1
        case_a_id = list_a.json()["items"][0]["id"]

        # Tenant B must see 0 records even when querying Tenant A's AWB or UUID
        list_b = await api_client.get(
            "/api/ndr?awb=DLV_SHARED_AWB", headers={"X-TMS-API-Key": TENANT_B_KEY}
        )
        assert list_b.status_code == 200
        assert list_b.json()["total"] == 0

        detail_b = await api_client.get(
            f"/api/ndr/{case_a_id}", headers={"X-TMS-API-Key": TENANT_B_KEY}
        )
        assert detail_b.status_code == 404

        # Poll for Tenant B creates its own isolated row with same ndr_id/awb
        poll_b = await api_client.post(
            "/api/ndr/poll", headers={"X-TMS-API-Key": TENANT_B_KEY}
        )
        assert poll_b.status_code == 200
        assert poll_b.json()["created_count"] == 1

        # Verify raw API keys never leak in API responses
        detail_a = await api_client.get(
            f"/api/ndr/{case_a_id}", headers={"X-TMS-API-Key": TENANT_A_KEY}
        )
        assert detail_a.status_code == 200
        body_text = detail_a.text
        assert TENANT_A_KEY not in body_text
        assert "9167021521" not in body_text  # Raw phone minimized/masked
        assert detail_a.json()["shipment"]["customer_phone_masked"] == "91XXXXXX21"


async def test_ndr_filtering_pagination_and_persistence_across_restart(
    migrated_test_db_url: str,
    db_session_factory,
) -> None:
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    fake_tms.seed_ndr(
        ndr_id="NDRF01",
        awb="DLVF01",
        reason_code="ADDRESS_ISSUE",
        preferred_language="hi",
    )
    fake_tms.seed_ndr(
        ndr_id="NDRF02",
        awb="DLVF02",
        reason_code="ADDRESS_ISSUE",
        preferred_language=None,
    )
    fake_tms.seed_ndr(
        ndr_id="NDRF03",
        awb="DLVF03",
        reason_code="COD_NOT_READY",
        preferred_language="ta",
    )
    fake_tms.seed_ndr(
        ndr_id="NDRF04",
        awb="DLVF04",
        reason_code="CUSTOMER_REFUSED",
        preferred_language="en",
    )

    tms_client, hc = _make_fake_tms_client(fake_tms)
    app1 = _mount_test_app(db_session_factory, tms_client)

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app1), base_url="http://testserver"
    ) as api1:
        headers = {"X-TMS-API-Key": TENANT_A_KEY}
        poll = await api1.post("/api/ndr/poll", headers=headers)
        assert poll.status_code == 200
        assert poll.json()["created_count"] == 4

        # Filter by reason_code
        by_reason = await api1.get("/api/ndr?reason_code=ADDRESS_ISSUE", headers=headers)
        assert by_reason.status_code == 200
        assert by_reason.json()["total"] == 2

        # Filter by missing preferred language
        by_missing_lang = await api1.get("/api/ndr?language=missing", headers=headers)
        assert by_missing_lang.status_code == 200
        assert by_missing_lang.json()["total"] == 1
        assert by_missing_lang.json()["items"][0]["ndr_id"] == "NDRF02"

        # Filter by AWB + status
        by_awb = await api1.get("/api/ndr?status=open&awb=DLVF03", headers=headers)
        assert by_awb.status_code == 200
        assert by_awb.json()["total"] == 1
        assert by_awb.json()["items"][0]["preferred_language"] == "ta"

        # Pagination
        p1 = await api1.get("/api/ndr?page=1&per_page=2", headers=headers)
        p2 = await api1.get("/api/ndr?page=2&per_page=2", headers=headers)
        assert p1.status_code == 200 and p2.status_code == 200
        assert p1.json()["total"] == 4
        assert p1.json()["total_pages"] == 2
        ids_p1 = {x["ndr_id"] for x in p1.json()["items"]}
        ids_p2 = {x["ndr_id"] for x in p2.json()["items"]}
        assert len(ids_p1) == 2 and len(ids_p2) == 2 and ids_p1.isdisjoint(ids_p2)
        target_id = p1.json()["items"][0]["id"]

    # Simulate fresh application restart with brand-new engine & FastAPI app instance
    engine2, sf2 = create_engine_and_sessionmaker(migrated_test_db_url)
    fake_tms2 = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    tms_client2, hc2 = _make_fake_tms_client(fake_tms2)
    app2 = _mount_test_app(sf2, tms_client2)
    try:
        async with hc2, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app2), base_url="http://testserver"
        ) as api2:
            after_restart = await api2.get(
                f"/api/ndr/{target_id}", headers={"X-TMS-API-Key": TENANT_A_KEY}
            )
            assert after_restart.status_code == 200
            assert after_restart.json()["id"] == target_id

            unknown_id = await api2.get(
                f"/api/ndr/{uuid4()}", headers={"X-TMS-API-Key": TENANT_A_KEY}
            )
            assert unknown_id.status_code == 404
    finally:
        await engine2.dispose()
