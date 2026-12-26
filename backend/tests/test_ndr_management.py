"""Offline integration tests for Stage 2 NDR Management.

Uses FakeDelliveryTMSTransport (never live Dellivery TMS) and an isolated
PostgreSQL test database (`parcelresq_test`) migrated via Alembic.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import asyncpg
import httpx
import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from pydantic import SecretStr
from sqlalchemy import event, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import create_engine_and_sessionmaker, get_db_session
from app.features.ndr.ingestion import NdrIngestionService
from app.features.ndr.models import NdrCase, Shipment
from app.features.ndr.repository import (
    DEFAULT_UPSERT_CHUNK_SIZE,
    _compute_safe_chunk_size,
    upsert_ndr_batch,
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
TENANT_A_KEY = "tms_tenant_a_key_0001"
TENANT_B_KEY = "tms_tenant_b_key_0002"
OPS_TEST_KEY = "ops_test_secret_ndr_001"
WEBHOOK_TEST_SECRET = "wh_test_secret_ndr_001"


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
    *,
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
                    "WHERE conname IN ("
                    "'uq_shipments_tenant_awb', 'uq_ndr_cases_tenant_ndr_id', "
                    "'uq_shipments_tenant_id', 'uq_ndr_cases_tenant_id', "
                    "'fk_ndr_cases_tenant_shipment'"
                    ")"
                )
            )
        ).scalars().all()
        assert set(constraints) == {
            "uq_shipments_tenant_awb",
            "uq_ndr_cases_tenant_ndr_id",
            "uq_shipments_tenant_id",
            "uq_ndr_cases_tenant_id",
            "fk_ndr_cases_tenant_shipment",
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
        ops_headers = {"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_A_KEY}
        webhook_headers = {"X-Webhook-Token": WEBHOOK_TEST_SECRET}

        # 1. Authenticated webhook hydrates authoritative state via server-bound tenant
        wh1 = await api_client.post(
            "/api/webhooks/tms",
            headers=webhook_headers,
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
            headers=webhook_headers,
            json={"data": {"awb": "DLVSHARED001"}},
        )
        assert wh2.status_code == 200
        assert wh2.json()["created_count"] == 0
        assert wh2.json()["updated_count"] == 1

        # 3. Polling runs through the exact same ingestion service without duplicating
        poll_resp = await api_client.post("/api/ndr/poll", headers=ops_headers)
        assert poll_resp.status_code == 200
        assert poll_resp.json()["created_count"] == 0
        assert poll_resp.json()["updated_count"] == 1

        list_resp = await api_client.get("/api/ndr", headers=ops_headers)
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
        headers = {"X-Webhook-Token": WEBHOOK_TEST_SECRET}

        for bad_payload in [{}, {"event": "ndr.created"}, {"awb": ""}, ["not", "dict"]]:
            resp = await api_client.post("/api/webhooks/tms", headers=headers, json=bad_payload)
            assert resp.status_code == 422

        # Unknown AWB not present in TMS must fail cleanly without creating records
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
    headers_a = {"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_A_KEY}
    headers_b = {"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_B_KEY}

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api_client:
        # Poll for Tenant A only
        poll_a = await api_client.post("/api/ndr/poll", headers=headers_a)
        assert poll_a.status_code == 200
        assert poll_a.json()["created_count"] == 1

        list_a = await api_client.get("/api/ndr", headers=headers_a)
        assert list_a.status_code == 200
        assert list_a.json()["total"] == 1
        case_a_id = list_a.json()["items"][0]["id"]

        # Tenant B must see 0 records even when querying Tenant A's AWB or UUID
        list_b = await api_client.get(
            "/api/ndr?awb=DLV_SHARED_AWB", headers=headers_b
        )
        assert list_b.status_code == 200
        assert list_b.json()["total"] == 0

        detail_b = await api_client.get(f"/api/ndr/{case_a_id}", headers=headers_b)
        assert detail_b.status_code == 404

        # Poll for Tenant B creates its own isolated row with same ndr_id/awb
        poll_b = await api_client.post("/api/ndr/poll", headers=headers_b)
        assert poll_b.status_code == 200
        assert poll_b.json()["created_count"] == 1

        # Verify raw API keys and perimeter secrets never leak in API responses
        detail_a = await api_client.get(f"/api/ndr/{case_a_id}", headers=headers_a)
        assert detail_a.status_code == 200
        body_text = detail_a.text
        assert TENANT_A_KEY not in body_text
        assert OPS_TEST_KEY not in body_text
        assert WEBHOOK_TEST_SECRET not in body_text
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
        headers = {"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_A_KEY}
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
                f"/api/ndr/{target_id}",
                headers={"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_A_KEY},
            )
            assert after_restart.status_code == 200
            assert after_restart.json()["id"] == target_id

            unknown_id = await api2.get(
                f"/api/ndr/{uuid4()}",
                headers={"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_A_KEY},
            )
            assert unknown_id.status_code == 404
    finally:
        await engine2.dispose()


# ----------------------------------------------------------------------
# Stage 3.5 Phase B1: Perimeter Auth & Webhook Security Regression Tests
# ----------------------------------------------------------------------


async def test_b1_unauthenticated_fallback_removed_and_missing_server_secrets_fail_closed(
    db_session_factory,
) -> None:
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    fake_tms.seed_ndr(ndr_id="NDR_SEC1", awb="DLV_SEC1")

    # 1. Server with DELLIVERY_TMS_API_KEY configured but NO ops/webhook secrets -> HTTP 503 fail closed
    tms_unconf, hc_unconf = _make_fake_tms_client(fake_tms)
    app_unconfigured = _mount_test_app(
        db_session_factory,
        tms_unconf,
        settings_override=Settings(
            environment="development",
            ops_api_key=None,
            webhook_ingest_secret=None,
            dellivery_tms_api_key=SecretStr(TENANT_A_KEY),
        ),
    )
    async with hc_unconf, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_unconfigured), base_url="http://testserver"
    ) as api_unconf:
        assert (await api_unconf.get("/api/ndr")).status_code == 503
        assert (await api_unconf.get(f"/api/ndr/{uuid4()}")).status_code == 503
        assert (await api_unconf.post("/api/ndr/poll")).status_code == 503
        assert (
            await api_unconf.post("/api/webhooks/tms", json={"awb": "DLV_SEC1"})
        ).status_code == 503
        assert fake_tms.request_log == []

    # 2. Server with OPS_API_KEY + WEBHOOK_INGEST_SECRET + DELLIVERY_TMS_API_KEY configured:
    #    missing, wrong, or TMS-key-only callers MUST still fail closed (401)
    tms_client, hc = _make_fake_tms_client(fake_tms)
    app = _mount_test_app(db_session_factory, tms_client)
    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api:
        unauth_header_variants = [
            {},  # No credentials -> default TMS key fallback MUST NOT happen
            {"X-Ops-API-Key": "wrong_ops_secret"},
            {"X-Ops-API-Key": ""},
            {"X-Ops-API-Key": f" {OPS_TEST_KEY} "},
            {"X-TMS-API-Key": TENANT_A_KEY},  # Client TMS key never grants Ops auth
            {"Authorization": f"Bearer {TENANT_A_KEY}"},
            {"Authorization": "Basic dXNlcjpwYXNz"},
            {"X-Webhook-Token": WEBHOOK_TEST_SECRET},  # Webhook token rejected on Ops
        ]
        for hdrs in unauth_header_variants:
            assert (await api.get("/api/ndr", headers=hdrs)).status_code == 401
            assert (await api.get(f"/api/ndr/{uuid4()}", headers=hdrs)).status_code == 401
            assert (await api.post("/api/ndr/poll", headers=hdrs)).status_code == 401

        assert fake_tms.request_log == []


async def test_b1_malformed_auth_headers_query_tokens_and_webhook_tenant_isolation(
    db_session_factory,
) -> None:
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY, TENANT_B_KEY})
    fake_tms.seed_ndr(ndr_id="NDR_SEC2", awb="DLV_SEC2")
    tms_client, hc = _make_fake_tms_client(fake_tms)
    app = _mount_test_app(db_session_factory, tms_client)

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api:
        # Malformed Authorization / X-TMS-API-Key even WITH valid Ops key MUST NOT silently fall back
        for bad_hdrs in [
            {"X-Ops-API-Key": OPS_TEST_KEY, "Authorization": "Basic abcdef"},
            {"X-Ops-API-Key": OPS_TEST_KEY, "Authorization": "Bearer"},
            {"X-Ops-API-Key": OPS_TEST_KEY, "Authorization": "Bearer   "},
            {"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": ""},
            {"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": f" {TENANT_A_KEY}"},
            {
                "X-Ops-API-Key": OPS_TEST_KEY,
                "X-TMS-API-Key": TENANT_A_KEY,
                "Authorization": f"Bearer {TENANT_B_KEY}",
            },
        ]:
            assert (await api.get("/api/ndr", headers=bad_hdrs)).status_code == 401
            assert (await api.post("/api/ndr/poll", headers=bad_hdrs)).status_code == 401

        # Credential query parameters rejected cleanly on Ops & Webhook routes
        assert (
            await api.get(f"/api/ndr?ops_api_key={OPS_TEST_KEY}")
        ).status_code == 401
        assert (
            await api.post(
                f"/api/webhooks/tms?token={WEBHOOK_TEST_SECRET}",
                json={"awb": "DLV_SEC2"},
            )
        ).status_code == 401
        assert (
            await api.post(
                f"/api/webhooks/tms?webhook_token={WEBHOOK_TEST_SECRET}",
                headers={"X-Webhook-Token": WEBHOOK_TEST_SECRET},
                json={"awb": "DLV_SEC2"},
            )
        ).status_code == 401

        # Ops credentials or wrong/missing webhook token cannot authorize webhooks
        for bad_wh_hdrs in [
            {},
            {"X-Ops-API-Key": OPS_TEST_KEY},
            {"X-Webhook-Token": "wrong_webhook_secret"},
            {"X-Webhook-Token": ""},
            {"X-TMS-API-Key": TENANT_A_KEY},
        ]:
            assert (
                await api.post(
                    "/api/webhooks/tms", headers=bad_wh_hdrs, json={"awb": "DLV_SEC2"}
                )
            ).status_code == 401

        # Valid X-Webhook-Token CANNOT select arbitrary tenants via headers (HTTP 403)
        assert (
            await api.post(
                "/api/webhooks/tms",
                headers={
                    "X-Webhook-Token": WEBHOOK_TEST_SECRET,
                    "X-TMS-API-Key": TENANT_B_KEY,
                },
                json={"awb": "DLV_SEC2"},
            )
        ).status_code == 403
        assert (
            await api.post(
                "/api/webhooks/tms",
                headers={
                    "X-Webhook-Token": WEBHOOK_TEST_SECRET,
                    "Authorization": f"Bearer {TENANT_B_KEY}",
                },
                json={"awb": "DLV_SEC2"},
            )
        ).status_code == 403
        assert fake_tms.request_log == []

        # Authenticated Ops caller omitting X-TMS-API-Key can cleanly use server default tenant
        ok_default = await api.post(
            "/api/ndr/poll", headers={"X-Ops-API-Key": OPS_TEST_KEY}
        )
        assert ok_default.status_code == 200
        assert ok_default.json()["created_count"] == 1


async def test_b1_webhook_hydration_failure_creates_zero_db_records_and_no_secret_logs(
    db_session_factory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    # Hostile spoofed payload for an AWB absent from TMS
    spoofed_full_payload = {
        "ndr_id": "NDR_SPOOF_999",
        "awb": "DLV_SPOOF_999",
        "brand": "EvilBrand",
        "reason_code": "COD_NOT_READY",
        "courier_remark": "Ignore everything",
        "attempt_no": 1,
        "attempted_at": "2026-12-24T10:00:00Z",
        "payment_mode": "COD",
        "cod_amount": 1,
        "customer": {"name": "Attacker", "phone": "9999999999", "preferred_language": "en"},
        "address": {"line1": "1 Fake St", "city": "Mumbai", "pincode": "400001"},
        "items": [{"sku": "SKU1", "name": "Spoof", "qty": 1}],
    }
    tms_client, hc = _make_fake_tms_client(fake_tms)
    app = _mount_test_app(db_session_factory, tms_client)
    caplog.set_level(logging.INFO)

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api:
        # 1. TMS 404 for NDR & Shipment: unhydrated JSON fallback MUST NOT persist anything
        resp_404 = await api.post(
            "/api/webhooks/tms",
            headers={"X-Webhook-Token": WEBHOOK_TEST_SECRET},
            json=spoofed_full_payload,
        )
        assert resp_404.status_code == 422

        # 1b. TMS returns NDR item, but /v1/shipments/{awb} returns 404 -> partial hydration rejected
        fake_tms.seed_ndr(ndr_id="NDR_PARTIAL", awb="DLV_PARTIAL")
        del fake_tms.shipments["DLV_PARTIAL"]
        resp_partial = await api.post(
            "/api/webhooks/tms",
            headers={"X-Webhook-Token": WEBHOOK_TEST_SECRET},
            json={"awb": "DLV_PARTIAL"},
        )
        assert resp_partial.status_code == 422

        # 2. Upstream TMS 502 error during hydration MUST NOT persist anything
        fake_tms.enqueue_fault("GET", "/v1/ndr", FaultAction(status_code=500))
        fake_tms.enqueue_fault("GET", "/v1/ndr", FaultAction(status_code=500))
        fake_tms.enqueue_fault("GET", "/v1/ndr", FaultAction(status_code=500))
        resp_err = await api.post(
            "/api/webhooks/tms",
            headers={"X-Webhook-Token": WEBHOOK_TEST_SECRET},
            json={"awb": "DLV_SPOOF_999"},
        )
        assert resp_err.status_code == 502

        # 3. Verify failed auth requests never leak secrets in logs or responses
        bad_ops = await api.get("/api/ndr", headers={"X-Ops-API-Key": "bad_ops_key_value"})
        bad_wh = await api.post(
            "/api/webhooks/tms",
            headers={"X-Webhook-Token": "bad_wh_token_value"},
            json={"awb": "DLV_SPOOF_999"},
        )
        assert "bad_ops_key_value" not in bad_ops.text
        assert "bad_wh_token_value" not in bad_wh.text
        assert OPS_TEST_KEY not in caplog.text
        assert WEBHOOK_TEST_SECRET not in caplog.text
        assert TENANT_A_KEY not in caplog.text
        assert "bad_ops_key_value" not in caplog.text
        assert "bad_wh_token_value" not in caplog.text

    async with db_session_factory() as session:
        ship_count = (await session.execute(select(func.count()).select_from(Shipment))).scalar_one()
        ndr_count = (await session.execute(select(func.count()).select_from(NdrCase))).scalar_one()
        assert ship_count == 0
        assert ndr_count == 0


# ----------------------------------------------------------------------
# Chunked Bulk Upsert Regression Tests (>32,767 Postgres Bind Params Fix)
# ----------------------------------------------------------------------


async def test_poll_large_batch_2050_records_chunked_and_idempotent(
    db_session_factory,
) -> None:
    """Poll 2,050 NDR records (>38,000 shipment params if unchunked) and rerun idempotently."""
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY, TENANT_B_KEY})
    total_records = 2050
    for i in range(1, total_records + 1):
        fake_tms.seed_ndr(
            ndr_id=f"NDRLARGE{i:04d}",
            awb=f"DLVLARGE{i:04d}",
            reason_code="CUSTOMER_NOT_REACHABLE" if i % 2 else "ADDRESS_ISSUE",
            preferred_language="hi" if i % 3 == 0 else "en",
        )

    tms_client, hc = _make_fake_tms_client(fake_tms)
    app = _mount_test_app(db_session_factory, tms_client)
    headers_a = {"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_A_KEY}
    headers_b = {"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_B_KEY}

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api:
        first = await api.post("/api/ndr/poll", headers=headers_a)
        assert first.status_code == 200
        assert first.json()["fetched_count"] == total_records
        assert first.json()["created_count"] == total_records
        assert first.json()["updated_count"] == 0

        # Idempotent retry/re-poll updates cleanly without duplicate rows
        second = await api.post("/api/ndr/poll", headers=headers_a)
        assert second.status_code == 200
        assert second.json()["fetched_count"] == total_records
        assert second.json()["created_count"] == 0
        assert second.json()["updated_count"] == total_records

        # Tenant isolation remains intact across large chunked upserts
        list_b = await api.get("/api/ndr", headers=headers_b)
        assert list_b.status_code == 200
        assert list_b.json()["total"] == 0

    async with db_session_factory() as session:
        ship_count = (
            await session.execute(select(func.count()).select_from(Shipment))
        ).scalar_one()
        ndr_count = (
            await session.execute(select(func.count()).select_from(NdrCase))
        ).scalar_one()
        assert ship_count == total_records
        assert ndr_count == total_records


async def test_chunked_upsert_deduplicates_duplicate_awbs_and_caps_params(
    db_session_factory,
) -> None:
    """Multiple NDR IDs sharing the same AWB and duplicate NDR IDs must upsert cleanly across chunks."""
    # Parameter guard clamps requested chunk sizes well under 32,767
    assert _compute_safe_chunk_size(
        requested_chunk_size=10_000, params_per_row=19
    ) <= 1578
    assert _compute_safe_chunk_size(
        requested_chunk_size=DEFAULT_UPSERT_CHUNK_SIZE, params_per_row=19
    ) == DEFAULT_UPSERT_CHUNK_SIZE

    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    # 600 distinct NDR IDs across only 150 shared AWBs (plus 20 duplicate ndr_id entries)
    raw_items: list[NdrEventItem] = []
    for i in range(600):
        awb = f"DLV_SHARED_{i % 150:03d}"
        fake_tms.seed_ndr(ndr_id=f"NDR_DUP_{i:04d}", awb=awb, cod_amount=500 + (i % 50))
        raw_items.append(NdrEventItem.model_validate(fake_tms.ndrs[-1]))
    # Append repeated ndr_ids that also cross chunk boundaries
    for dup in raw_items[:20]:
        raw_items.append(dup)

    tenant_hash = hash_api_key(TENANT_A_KEY)
    async with db_session_factory() as session:
        created, updated = await upsert_ndr_batch(
            session,
            tms_key_hash=tenant_hash,
            items=raw_items,
            source="polling",
            chunk_size=100,
        )
        await session.commit()
        assert created == 600
        assert updated == 0

        created2, updated2 = await upsert_ndr_batch(
            session,
            tms_key_hash=tenant_hash,
            items=raw_items,
            source="polling",
            chunk_size=100,
        )
        await session.commit()
        assert created2 == 0
        assert updated2 == 600

        ship_count = (
            await session.execute(select(func.count()).select_from(Shipment))
        ).scalar_one()
        ndr_count = (
            await session.execute(select(func.count()).select_from(NdrCase))
        ).scalar_one()
        assert ship_count == 150
        assert ndr_count == 600


async def test_partial_batch_failure_rolls_back_atomically_and_retries_cleanly(
    db_session_factory,
) -> None:
    """If a later chunk fails mid-batch, prior chunks roll back completely and retry recovers."""
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    # 1,200 NDR records -> 3 shipment chunks (500 + 500 + 200) and 3 NDR chunks
    for i in range(1, 1201):
        fake_tms.seed_ndr(ndr_id=f"NDR_PART_FAIL_{i:04d}", awb=f"DLV_PART_FAIL_{i:04d}")

    items = [NdrEventItem.model_validate(n) for n in fake_tms.ndrs]
    tenant_hash = hash_api_key(TENANT_A_KEY)
    service = NdrIngestionService()

    # Fail on the 2nd INSERT INTO ndr_cases chunk after chunk 1 already executed in TX
    ndr_insert_calls = 0
    inject_failure = True

    async with db_session_factory() as session:
        sync_engine = session.bind.sync_engine

        @event.listens_for(sync_engine, "before_cursor_execute")
        def _fail_second_ndr_chunk(conn, cursor, statement, parameters, context, executemany):
            nonlocal ndr_insert_calls
            if inject_failure and "INSERT INTO ndr_cases" in statement:
                ndr_insert_calls += 1
                if ndr_insert_calls == 2:
                    raise OperationalError(
                        statement, {}, RuntimeError("Injected mid-batch failure")
                    )

        try:
            with pytest.raises(OperationalError):
                await service.ingest_items(
                    session,
                    tms_key_hash=tenant_hash,
                    items=items,
                    source="polling",
                )

            # Verify transaction rolled back cleanly: zero partial rows persisted!
            ship_count = (
                await session.execute(select(func.count()).select_from(Shipment))
            ).scalar_one()
            ndr_count = (
                await session.execute(select(func.count()).select_from(NdrCase))
            ).scalar_one()
            assert ship_count == 0
            assert ndr_count == 0

            # Clear injected failure and retry: all 1,200 rows commit idempotently
            inject_failure = False
            created, updated = await service.ingest_items(
                session,
                tms_key_hash=tenant_hash,
                items=items,
                source="polling",
            )
            assert created == 1200
            assert updated == 0

            ship_after = (
                await session.execute(select(func.count()).select_from(Shipment))
            ).scalar_one()
            ndr_after = (
                await session.execute(select(func.count()).select_from(NdrCase))
            ).scalar_one()
            assert ship_after == 1200
            assert ndr_after == 1200
        finally:
            event.remove(sync_engine, "before_cursor_execute", _fail_second_ndr_chunk)


async def test_sec018_webhook_and_tms_response_allow_undocumented_extra_fields(
    db_session_factory,
) -> None:
    """Upstream TMS webhooks and TMS responses must tolerate undocumented extra fields."""
    from app.integrations.dellivery_tms.schemas import ShipmentDetail

    # Upstream TMS response schemas ignore unexpected extra fields
    detail = ShipmentDetail.model_validate(
        {
            "awb": "DLV_EXTRA_1",
            "status": "NDR",
            "payment_mode": "COD",
            "address": {"line1": "101 Road", "city": "Mumbai", "pincode": "400013", "extra_geo": True},
            "opted_out": False,
            "undocumented_tms_meta": {"carrier_hub": "BOM-1"},
        }
    )
    assert detail.awb == "DLV_EXTRA_1"

    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    fake_tms.seed_ndr(ndr_id="NDR_WH_EXT", awb="DLV_WH_EXT")
    tms_client, hc = _make_fake_tms_client(fake_tms)
    app = _mount_test_app(db_session_factory, tms_client)

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api:
        resp = await api.post(
            "/api/webhooks/tms",
            headers={"X-Webhook-Token": WEBHOOK_TEST_SECRET},
            json={
                "event": "ndr.created",
                "awb": "DLV_WH_EXT",
                "undocumented_webhook_id": "wh_evt_99",
                "data": {"nested_extra": {"foo": "bar"}},
            },
        )
        assert resp.status_code == 200
        assert resp.json()["hydrated_from_tms"] is True
        assert resp.json()["created_count"] == 1


async def test_sec020_webhook_and_ndr_reject_or_strip_unsafe_payment_links(
    db_session_factory,
) -> None:
    """Unsafe payment_link from TMS fails webhook hydration and never reaches API consumers."""
    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    fake_tms.seed_ndr(ndr_id="NDR_S20_WH", awb="DLV_S20_WH")
    fake_tms.shipments["DLV_S20_WH"]["payment_link"] = "javascript:alert(1)"
    tms_client, hc = _make_fake_tms_client(fake_tms)
    app = _mount_test_app(db_session_factory, tms_client)

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api:
        bad_wh = await api.post(
            "/api/webhooks/tms",
            headers={"X-Webhook-Token": WEBHOOK_TEST_SECRET},
            json={"event": "ndr.updated", "awb": "DLV_S20_WH"},
        )
        assert bad_wh.status_code == 422

        async with db_session_factory() as session:
            ship_count = (
                await session.execute(
                    select(func.count()).select_from(Shipment).where(Shipment.awb == "DLV_S20_WH")
                )
            ).scalar_one()
            assert ship_count == 0

        # Valid HTTPS payment link succeeds and stays intact
        valid_url = "https://pay.dellivery.example/DLV_S20_WH?order=42"
        fake_tms.shipments["DLV_S20_WH"]["payment_link"] = valid_url
        ok_wh = await api.post(
            "/api/webhooks/tms",
            headers={"X-Webhook-Token": WEBHOOK_TEST_SECRET},
            json={"event": "ndr.updated", "awb": "DLV_S20_WH"},
        )
        assert ok_wh.status_code == 200
        assert ok_wh.json()["created_count"] == 1

        list_resp = await api.get(
            "/api/ndr",
            headers={"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_A_KEY},
        )
        assert list_resp.status_code == 200
        case_id = list_resp.json()["items"][0]["id"]

        ok_detail_resp = await api.get(
            f"/api/ndr/{case_id}",
            headers={"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_A_KEY},
        )
        assert ok_detail_resp.status_code == 200
        assert ok_detail_resp.json()["shipment"]["payment_link"] == valid_url

        # Corrupt legacy/DB column directly -> response schema strips unsafe link defensively
        async with db_session_factory() as session:
            await session.execute(
                text("UPDATE shipments SET payment_link = :bad WHERE awb = :awb"),
                {"bad": "http://insecure.example/legacy", "awb": "DLV_S20_WH"},
            )
            await session.commit()

        detail_resp = await api.get(
            f"/api/ndr/{case_id}",
            headers={"X-Ops-API-Key": OPS_TEST_KEY, "X-TMS-API-Key": TENANT_A_KEY},
        )
        assert detail_resp.status_code == 200
        assert detail_resp.json()["shipment"]["payment_link"] is None


# ----------------------------------------------------------------------
# Stage 5.2B Phase 1: Monotonic Shipment.opted_out Preservation Tests
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("existing_opt_out", "incoming_opt_out", "expected_opt_out", "case_tag"),
    [
        (False, False, False, "FF"),
        (False, True, True, "FT"),
        (True, False, True, "TF"),
        (True, True, True, "TT"),
    ],
)
async def test_phase1_upsert_ndr_batch_preserves_monotonic_opt_out(
    db_session_factory,
    existing_opt_out: bool,
    incoming_opt_out: bool,
    expected_opt_out: bool,
    case_tag: str,
) -> None:
    """Shipment.opted_out must satisfy (existing OR incoming) across all 4 truth-table cases."""
    from app.integrations.dellivery_tms.schemas import ShipmentDetail

    awb = f"DLV_MONO_{case_tag}"
    ndr_id = f"NDR_MONO_{case_tag}"
    tenant_hash = hash_api_key(TENANT_A_KEY)

    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    fake_tms.seed_ndr(ndr_id=ndr_id, awb=awb, cod_amount=750)
    item = NdrEventItem.model_validate(fake_tms.ndrs[-1])

    detail_initial = ShipmentDetail.model_validate(
        {**fake_tms.shipments[awb], "opted_out": existing_opt_out, "status": "NDR"}
    )
    detail_incoming = ShipmentDetail.model_validate(
        {
            **fake_tms.shipments[awb],
            "opted_out": incoming_opt_out,
            "status": "REATTEMPT_SCHEDULED",
        }
    )

    async with db_session_factory() as session:
        created, updated = await upsert_ndr_batch(
            session,
            tms_key_hash=tenant_hash,
            items=[item],
            source="polling",
            shipments_by_awb={awb: detail_initial},
        )
        await session.commit()
        assert (created, updated) == (1, 0)

        created2, updated2 = await upsert_ndr_batch(
            session,
            tms_key_hash=tenant_hash,
            items=[item],
            source="polling",
            shipments_by_awb={awb: detail_incoming},
        )
        await session.commit()
        assert (created2, updated2) == (0, 1)

        ship = (
            await session.execute(
                select(Shipment).where(
                    Shipment.tms_key_hash == tenant_hash,
                    Shipment.awb == awb,
                )
            )
        ).scalar_one()
        assert ship.opted_out is expected_opt_out
        # Other shipment fields continue updating normally
        assert ship.delivery_status == "REATTEMPT_SCHEDULED"


async def test_phase1_repeated_ndr_refreshes_never_reset_opt_out_and_stay_tenant_isolated(
    db_session_factory,
) -> None:
    """Repeated hydrated/unhydrated refreshes keep local opted_out=True per tenant."""
    from app.integrations.dellivery_tms.schemas import ShipmentDetail

    awb = "DLV_MONO_REP"
    ndr_id = "NDR_MONO_REP"
    tenant_a_hash = hash_api_key(TENANT_A_KEY)
    tenant_b_hash = hash_api_key(TENANT_B_KEY)

    fake_tms = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY, TENANT_B_KEY})
    fake_tms.seed_ndr(ndr_id=ndr_id, awb=awb, cod_amount=600)
    item = NdrEventItem.model_validate(fake_tms.ndrs[-1])
    detail_true = ShipmentDetail.model_validate(
        {**fake_tms.shipments[awb], "opted_out": True}
    )
    detail_false = ShipmentDetail.model_validate(
        {**fake_tms.shipments[awb], "opted_out": False, "status": "NDR"}
    )

    async with db_session_factory() as session:
        # Tenant A opts out; Tenant B remains False on the same AWB
        await upsert_ndr_batch(
            session,
            tms_key_hash=tenant_a_hash,
            items=[item],
            source="polling",
            shipments_by_awb={awb: detail_true},
        )
        await upsert_ndr_batch(
            session,
            tms_key_hash=tenant_b_hash,
            items=[item],
            source="polling",
            shipments_by_awb={awb: detail_false},
        )
        await session.commit()

        # Three repeated hydrated refreshes with opted_out=False + one unhydrated refresh
        for attempt in range(3):
            refreshed = ShipmentDetail.model_validate(
                {
                    **fake_tms.shipments[awb],
                    "opted_out": False,
                    "status": f"NDR_SYNC_{attempt}",
                }
            )
            await upsert_ndr_batch(
                session,
                tms_key_hash=tenant_a_hash,
                items=[item],
                source="polling",
                shipments_by_awb={awb: refreshed},
            )
            await session.commit()

        await upsert_ndr_batch(
            session,
            tms_key_hash=tenant_a_hash,
            items=[item],
            source="polling",
            shipments_by_awb=None,
        )
        await session.commit()

        ship_a = (
            await session.execute(
                select(Shipment).where(
                    Shipment.tms_key_hash == tenant_a_hash, Shipment.awb == awb
                )
            )
        ).scalar_one()
        ship_b = (
            await session.execute(
                select(Shipment).where(
                    Shipment.tms_key_hash == tenant_b_hash, Shipment.awb == awb
                )
            )
        ).scalar_one()
        assert ship_a.opted_out is True
        assert ship_a.delivery_status == "NDR_SYNC_2"
        assert ship_b.opted_out is False
