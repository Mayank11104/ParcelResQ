"""Stage 5.2B Phase 7 end-to-end integration & security regression tests.

Covers integrated cross-module flows across NDR Management, Recovery Management,
Operations Monitor, Analytics, Conversations (`cancel-pending`), and Customer Chat
strictly offline against `parcelresq_test` PostgreSQL.
"""

import asyncio
import base64
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path

import asyncpg
import httpx
import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.engine import make_url

from app.core.config import Settings, get_settings
from app.core.database import create_engine_and_sessionmaker, get_db_session
from app.features.auth.router import reset_login_rate_limiters, router as auth_router
from app.features.auth.security import hash_operator_password
from app.features.automation.models import RecoveryActivationDecision
from app.features.automation.recovery_queue import (
    RecoveryActivationService,
    set_automated_contact_paused,
)
from app.features.automation.router import router as automation_router
from app.features.conversations.models import Conversation, ConversationMessage
from app.features.conversations.router import router as conversations_router
from app.features.ndr.ingestion import NdrIngestionService
from app.features.ndr.models import NdrCase, Shipment
from app.features.ndr.router import router as ndr_router
from app.features.operations.router import router as operations_router
from app.features.recovery.models import TmsOperation
from app.features.recovery.repository import compute_request_fingerprint
from app.features.recovery.router import router as recovery_router
from app.features.recovery.state_machine import OperationStatus
from app.integrations.dellivery_tms import (
    DelliveryTMSClient,
    PerKeyRateLimiterRegistry,
)
from app.integrations.dellivery_tms.schemas import NdrEventItem
from app.shared.dependencies import TenantContext, get_tms_client
from app.shared.security import hash_api_key, mask_api_key

BACKEND_DIR = Path(__file__).resolve().parents[1]
TENANT_A_KEY = "tms_phase7_tenant_a_0001"
TENANT_B_KEY = "tms_phase7_tenant_b_0002"
TENANT_A_HASH = hash_api_key(TENANT_A_KEY)
TENANT_B_HASH = hash_api_key(TENANT_B_KEY)
OPS_KEY = "ops_phase7_secret_key_012345"
OP_SECRET = "op_phase7_signing_secret_0123456789abcdef"
OP_PASSWORD = "Phase7OpPassword!99"
OP_PASSWORD_HASH = hash_operator_password(OP_PASSWORD, salt=b"phase7salt123456")


def _gen_key() -> str:
    return base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")


def _tenant(raw_key: str) -> TenantContext:
    return TenantContext(
        tms_key_hash=hash_api_key(raw_key),
        masked_key=mask_api_key(raw_key),
        _api_key=SecretStr(raw_key),
    )


def _ndr_payload(ndr_id: str, awb: str, *, phone: str, attempted_at: str) -> dict:
    return {
        "ndr_id": ndr_id,
        "awb": awb,
        "brand": "DemoBrand",
        "reason_code": "CUSTOMER_NOT_REACHABLE",
        "courier_remark": "Phone off",
        "attempt_no": 2,
        "attempted_at": attempted_at,
        "status": "open",
        "payment_mode": "COD",
        "cod_amount": 1200,
        "customer": {"name": "Meera Nair", "phone": phone, "preferred_language": "en"},
        "address": {
            "line1": "99 Hidden St",
            "city": "Pune",
            "pincode": "411001",
            "landmark": "Near Park",
        },
        "items": [{"sku": "SKU-9", "name": "Kurta", "qty": 1}],
    }


def _shipment_payload(awb: str, *, status: str = "NDR") -> dict:
    return {
        "awb": awb,
        "brand": "DemoBrand",
        "status": status,
        "payment_mode": "COD",
        "cod_amount": 1200,
        "opted_out": False,
        "address": {
            "line1": "99 Hidden St",
            "city": "Pune",
            "pincode": "411001",
            "landmark": "Near Park",
        },
        "next_attempt": None,
        "payment_link": None,
        "timeline": [],
    }


def _build_test_db_url() -> str:
    base_url = Settings().require_database_url()
    test_url = make_url(base_url).set(database="parcelresq_test")
    assert test_url.database == "parcelresq_test"
    return test_url.render_as_string(hide_password=False)


async def _ensure_test_database(test_url: str) -> None:
    parsed = make_url(test_url)
    conn = await asyncpg.connect(
        user=parsed.username,
        password=parsed.password,
        database="postgres",
        host=parsed.host,
        port=parsed.port or 5432,
        timeout=5,
    )
    try:
        exists = await conn.fetchval(
            "SELECT 1 FROM pg_database WHERE datname = $1", "parcelresq_test"
        )
        if not exists:
            await conn.execute('CREATE DATABASE "parcelresq_test"')
    finally:
        await conn.close()


@pytest.fixture(scope="module")
def phase7_db_url() -> str:
    test_url = _build_test_db_url()
    asyncio.run(_ensure_test_database(test_url))
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", test_url)
    alembic_command.upgrade(cfg, "head")
    return test_url


@pytest.fixture()
async def p7_sf(phase7_db_url: str):
    engine, sf = create_engine_and_sessionmaker(phase7_db_url)
    async with sf() as session:
        await session.execute(
            text(
                "TRUNCATE TABLE conversation_reminder_attempts, recovery_activation_decisions, "
                "automation_job_runs, automation_controls, ndr_ingestion_state, ndr_backfill_jobs, "
                "conversation_notes, conversation_messages, conversations, customer_opt_outs, "
                "tms_operations, ndr_cases, shipments RESTART IDENTITY CASCADE"
            )
        )
        await session.commit()
    try:
        yield sf
    finally:
        await engine.dispose()


def _make_settings() -> Settings:
    return Settings(
        ops_api_key=SecretStr(OPS_KEY),
        dellivery_tms_api_key=SecretStr(TENANT_A_KEY),
        operator_auth_secret=SecretStr(OP_SECRET),
        demo_operator_username="ops.p7",
        demo_operator_password_hash=SecretStr(OP_PASSWORD_HASH),
        demo_operator_tms_api_key=SecretStr(TENANT_A_KEY),
        message_encryption_key=SecretStr(_gen_key()),
        address_draft_encryption_key=SecretStr(_gen_key()),
        bedrock_require_regional_residency=True,
        aws_region="ap-south-1",
        bedrock_model_id="global.amazon.nova-2-lite-v1:0",
        automated_contact_enabled=False,
        max_ndr_age_hours=72,
    )


def _make_app(sf, settings: Settings, tms: DelliveryTMSClient) -> FastAPI:
    app = FastAPI()
    app.include_router(auth_router)
    app.include_router(ndr_router)
    app.include_router(recovery_router)
    app.include_router(operations_router)
    app.include_router(automation_router)
    app.include_router(conversations_router)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_tms_client] = lambda: tms

    async def _db():
        async with sf() as s:
            yield s

    app.dependency_overrides[get_db_session] = _db
    return app


async def test_integrated_ndr_recovery_operations_analytics_and_tenant_isolation(p7_sf) -> None:
    now = datetime.now(timezone.utc)
    recent_iso = (now - timedelta(hours=4)).isoformat()
    stale_iso = (now - timedelta(hours=120)).isoformat()

    async def handler(request: httpx.Request) -> httpx.Response:
        awb = request.url.path.split("/")[-1]
        return httpx.Response(200, json=_shipment_payload(awb, status="NDR"))

    tms = DelliveryTMSClient(
        base_url="https://mock.tms.local",
        http_client=httpx.AsyncClient(
            base_url="https://mock.tms.local", transport=httpx.MockTransport(handler)
        ),
        rate_limiter=PerKeyRateLimiterRegistry(rpm_limit=200, window_seconds=1.0),
    )
    settings = _make_settings()
    reset_login_rate_limiters()
    app = _make_app(p7_sf, settings, tms)
    try:
        # 1. Seed Tenant A (1 fresh delivered+recovered, 1 accepted-only unconfirmed, 1 stale) + Tenant B (1 isolated)
        ingest = NdrIngestionService()
        async with p7_sf() as session:
            await ingest.ingest_items(
                session,
                tms_key_hash=TENANT_A_HASH,
                items=[
                    NdrEventItem.model_validate(_ndr_payload("P7-1", "AWB-P7-DEL", phone="9000000011", attempted_at=recent_iso)),
                    NdrEventItem.model_validate(_ndr_payload("P7-2", "AWB-P7-ACC", phone="9000000012", attempted_at=recent_iso)),
                    NdrEventItem.model_validate(_ndr_payload("P7-3", "AWB-P7-OLD", phone="9000000013", attempted_at=stale_iso)),
                ],
                source="polling",
            )
            await ingest.ingest_items(
                session,
                tms_key_hash=TENANT_B_HASH,
                items=[
                    NdrEventItem.model_validate(_ndr_payload("P7-B1", "AWB-P7-B1", phone="9000000099", attempted_at=recent_iso)),
                ],
                source="polling",
            )
            # Zero conversations created just from import!
            assert (await session.execute(select(Conversation))).scalars().all() == []

            # Activate AWB-P7-DEL and AWB-P7-ACC explicitly
            await set_automated_contact_paused(session, paused=False, tms_key_hash=None)
            act = RecoveryActivationService(settings=settings, now_fn=lambda: now)
            res = await act.activate_eligible_ndrs(
                session, tenant=_tenant(TENANT_A_KEY), tms_client=tms, max_items=10
            )
            assert res.activated == 2
            assert res.rejected == 1

            # Mark AWB-P7-DEL as DELIVERED with a SUCCEEDED reattempt op -> counts as verified_rto_avoided!
            ship_del = (
                await session.execute(select(Shipment).where(Shipment.awb == "AWB-P7-DEL"))
            ).scalar_one()
            ship_del.delivery_status = "DELIVERED"
            op_ok = TmsOperation(
                tms_key_hash=TENANT_A_HASH,
                shipment_id=ship_del.id,
                awb="AWB-P7-DEL",
                operation_type="reattempt",
                status=OperationStatus.SUCCEEDED.value,
                idempotency_key="idem-p7-ok",
                request_fingerprint=compute_request_fingerprint("reattempt", "AWB-P7-DEL", None, {"date": "2026-12-28", "slot": "morning"}),
                request_payload={"date": "2026-12-28", "slot": "morning"},
                attempt_count=1,
            )
            # Mark AWB-P7-ACC as awaiting_confirmation ONLY (NO succeeded TMS op, NOT delivered!)
            conv_acc = (
                await session.execute(select(Conversation).where(Conversation.awb == "AWB-P7-ACC"))
            ).scalar_one()
            conv_acc.workflow_stage = "awaiting_confirmation"
            conv_acc.pending_action_type = "reattempt"
            session.add(op_ok)
            await session.commit()
            conv_acc_id = conv_acc.id

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            # 2. Auth guards enforced on ALL new endpoints
            assert (await client.get("/api/analytics/summary")).status_code == 401
            assert (await client.get("/api/operations/health")).status_code == 401
            assert (await client.get("/api/recovery/summary")).status_code == 401
            assert (await client.get("/api/recovery/cases")).status_code == 401

            headers_a = {"X-Ops-API-Key": OPS_KEY, "X-TMS-API-Key": TENANT_A_KEY}
            headers_b = {"X-Ops-API-Key": OPS_KEY, "X-TMS-API-Key": TENANT_B_KEY}

            # 3. NDR filters & enrichment
            ndr_elig = await client.get("/api/ndr?eligibility=eligible", headers=headers_a)
            assert ndr_elig.status_code == 200
            elig_awbs = {i["awb"] for i in ndr_elig.json()["items"]}
            assert elig_awbs == {"AWB-P7-ACC"}

            # 4. Analytics strict epistemic separation & tenant isolation
            ana_a = await client.get("/api/analytics/summary", headers=headers_a)
            assert ana_a.status_code == 200
            assert ana_a.headers.get("cache-control") == "no-store"
            body_a = ana_a.json()
            assert body_a["total_ndrs_received"] == 3
            assert body_a["customers_contacted"] == 2
            assert body_a["customer_accepted_recovery"] == 1
            assert body_a["confirmed_tms_actions"] == 1
            assert body_a["reattempts_scheduled"] == 1
            assert body_a["delivered_shipments"] == 1
            assert body_a["verified_rto_avoided"] == 1

            ana_b = await client.get("/api/analytics/summary", headers=headers_b)
            assert ana_b.status_code == 200
            assert ana_b.json()["total_ndrs_received"] == 1
            assert ana_b.json()["verified_rto_avoided"] == 0

            # 5. Recovery summary & joined cases (tenant isolated)
            rec_sum = await client.get("/api/recovery/summary", headers=headers_a)
            assert rec_sum.status_code == 200
            assert rec_sum.json()["total_cases"] == 3
            assert rec_sum.json()["awaiting_confirmation"] == 1
            assert rec_sum.json()["confirmed_recovery"] == 1

            rec_cases = await client.get("/api/recovery/cases?awb=AWB-P7-B1", headers=headers_a)
            assert rec_cases.status_code == 200
            assert rec_cases.json()["total"] == 0

            # 6. Operations Monitor honest health checks
            health = await client.get("/api/operations/health", headers=headers_a)
            assert health.status_code == 200
            h = health.json()
            assert h["database"]["status"] == "ok"
            assert h["tms"]["status"] == "configured_unprobed"
            assert h["messaging_transport"]["status"] == "persisted_only"
            assert h["ai"]["status"] == "residency_blocked"

            # 7. Operator JWT login + cancel-pending action
            login = await client.post(
                "/api/auth/login",
                json={"username": "ops.p7", "password": OP_PASSWORD},
            )
            assert login.status_code == 200
            jwt = login.json()["access_token"]
            cancel = await client.post(
                f"/api/conversations/{conv_acc_id}/cancel-pending",
                headers={"Authorization": f"Bearer {jwt}"},
            )
            assert cancel.status_code == 200
            async with p7_sf() as session:
                conv_after_cancel = (
                    await session.execute(select(Conversation).where(Conversation.id == conv_acc_id))
                ).scalar_one()
                assert conv_after_cancel.workflow_stage == "collecting_details"
                assert conv_after_cancel.pending_action_type is None

            # Cancel blocked (409) when executing/reconciling!
            async with p7_sf() as session:
                conv_exec = (
                    await session.execute(select(Conversation).where(Conversation.id == conv_acc_id))
                ).scalar_one()
                conv_exec.workflow_stage = "executing"
                await session.commit()
            cancel_blocked = await client.post(
                f"/api/conversations/{conv_acc_id}/cancel-pending",
                headers={"Authorization": f"Bearer {jwt}"},
            )
            assert cancel_blocked.status_code == 409
    finally:
        await tms.aclose()
