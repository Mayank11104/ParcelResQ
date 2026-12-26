"""Stage 5.2B Phase 6 comprehensive offline test suite (all 24 scenarios).

Runs strictly offline against PostgreSQL `parcelresq_test`, custom mock HTTPX
transports (zero live Dellivery TMS calls), and offline evaluation mocks.
"""

import asyncio
import base64
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from uuid import uuid4

import asyncpg
import httpx
import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url

from app.core.config import Settings, get_settings
from app.core.database import create_engine_and_sessionmaker, get_db_session
from app.features.automation.backfill import (
    BackfillConflictError,
    HistoricalNdrBackfillManager,
)
from app.features.automation.maintenance import MessageMaintenanceService
from app.features.automation.models import (
    AutomationControl,
    AutomationJobRun,
    ConversationReminderAttempt,
    NdrBackfillJob,
    NdrIngestionState,
    RecoveryActivationDecision,
)
from app.features.automation.polling import ContinuousNdrPoller
from app.features.automation.recovery_queue import (
    RecoveryActivationService,
    set_automated_contact_paused,
)
from app.features.automation.reminders import DurableReminderWorker
from app.features.automation.router import router as automation_router
from app.features.conversations.message_crypto import (
    decrypt_message_content,
    is_encrypted_message_envelope,
)
from app.features.conversations.models import Conversation, ConversationMessage
from app.features.conversations.service import ConversationService
from app.features.evaluation.dataset import (
    EvaluationScenario,
    build_default_evaluation_dataset,
)
from app.features.evaluation.harness import run_evaluation_harness
from app.features.ndr.ingestion import NdrIngestionService
from app.features.ndr.models import NdrCase, Shipment
from app.features.ndr.router import reset_webhook_rate_limiters, router as ndr_router
from app.features.recovery.dispatcher import TmsOperationDispatcher
from app.features.recovery.models import CustomerOptOut, TmsOperation
from app.features.recovery.repository import compute_request_fingerprint
from app.features.recovery.state_machine import OperationStatus
from app.integrations.dellivery_tms import (
    DelliveryTMSClient,
    PerKeyRateLimiterRegistry,
)
from app.shared.dependencies import TenantContext, get_tms_client
from app.shared.security import hash_api_key, hash_phone, mask_api_key

BACKEND_DIR = Path(__file__).resolve().parents[1]
TENANT_A_KEY = "tms_phase6_tenant_a_0001"
TENANT_B_KEY = "tms_phase6_tenant_b_0002"
TENANT_A_HASH = hash_api_key(TENANT_A_KEY)
TENANT_B_HASH = hash_api_key(TENANT_B_KEY)
OPS_KEY = "ops_phase6_secret_key_012345"
WEBHOOK_SECRET = "wh_phase6_secret_012345"


def _tenant(raw_key: str) -> TenantContext:
    return TenantContext(
        tms_key_hash=hash_api_key(raw_key),
        masked_key=mask_api_key(raw_key),
        _api_key=SecretStr(raw_key),
    )


def _gen_key() -> str:
    return base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")


def _ndr_payload(
    ndr_id: str,
    awb: str,
    *,
    attempted_at: str = "2026-12-26T05:00:00Z",
    phone: str = "9876543210",
    lang: str = "en",
) -> dict:
    return {
        "ndr_id": ndr_id,
        "awb": awb,
        "brand": "DemoBrand",
        "reason_code": "CUSTOMER_NOT_REACHABLE",
        "courier_remark": "Door locked",
        "attempt_no": 1,
        "attempted_at": attempted_at,
        "status": "open",
        "payment_mode": "COD",
        "cod_amount": 999,
        "customer": {"name": "Asha Rao", "phone": phone, "preferred_language": lang},
        "address": {
            "line1": "123 Secret St",
            "city": "Mumbai",
            "pincode": "400001",
            "landmark": "Near Metro",
        },
        "items": [{"sku": "SKU-1", "name": "Shoe", "qty": 1}],
    }


def _shipment_payload(
    awb: str,
    *,
    status: str = "NDR",
    opted_out: bool = False,
    payment_mode: str = "COD",
    timeline: list[dict] | None = None,
) -> dict:
    return {
        "awb": awb,
        "brand": "DemoBrand",
        "status": status,
        "payment_mode": payment_mode,
        "cod_amount": 999,
        "opted_out": opted_out,
        "address": {
            "line1": "123 Secret St",
            "city": "Mumbai",
            "pincode": "400001",
            "landmark": "Near Metro",
        },
        "next_attempt": None,
        "payment_link": None,
        "timeline": timeline or [],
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
def phase6_db_url() -> str:
    test_url = _build_test_db_url()
    asyncio.run(_ensure_test_database(test_url))
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", test_url)
    alembic_command.upgrade(cfg, "head")
    return test_url


@pytest.fixture()
async def p6_sf(phase6_db_url: str):
    engine, sf = create_engine_and_sessionmaker(phase6_db_url)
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


def _make_tms_client(handler) -> DelliveryTMSClient:
    transport = httpx.MockTransport(handler)
    http_client = httpx.AsyncClient(
        base_url="https://mock.tms.local", transport=transport
    )
    limiter = PerKeyRateLimiterRegistry(rpm_limit=500, window_seconds=1.0)
    return DelliveryTMSClient(
        base_url="https://mock.tms.local",
        http_client=http_client,
        rate_limiter=limiter,
        max_retries=2,
        retry_base_seconds=0.0,
        retry_max_seconds=0.0,
    )


def _settings(*, msg_key: str | None = None, **overrides) -> Settings:
    kwargs: dict = {
        "ops_api_key": SecretStr(OPS_KEY),
        "webhook_ingest_secret": SecretStr(WEBHOOK_SECRET),
        "webhook_tms_api_key": SecretStr(TENANT_A_KEY),
        "dellivery_tms_api_key": SecretStr(TENANT_A_KEY),
        "message_encryption_key": SecretStr(msg_key) if msg_key is not None else None,
        "address_draft_encryption_key": SecretStr(_gen_key()),
        "max_ndr_age_hours": 72,
        "automated_contact_enabled": False,
        "max_contacts_per_tenant_per_day": 10,
        "max_contacts_global_per_day": 20,
    }
    kwargs.update(overrides)
    return Settings(**kwargs)


# ---------------------------------------------------------------------------
# Tests 1–5, 7, 10, 22, 23: Historical Backfill
# ---------------------------------------------------------------------------
async def test_backfill_pagination_dedup_pause_resume_crash_shift_and_5xx(p6_sf) -> None:
    now = datetime(2026, 12, 26, 6, 0, 0, tzinfo=timezone.utc)
    pages_call_count: list[int] = []
    shift_mode = {"triggered": False, "fail_5xx": False, "rate_limit_once": False}

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/ndr":
            page = int(request.url.params["page"])
            pages_call_count.append(page)
            if shift_mode["rate_limit_once"]:
                shift_mode["rate_limit_once"] = False
                return httpx.Response(
                    429,
                    headers={"Retry-After": "0"},
                    json={"error": "rate_limited"},
                )
            if shift_mode["fail_5xx"]:
                return httpx.Response(503, json={"error": "upstream_down"})

            # Simulate changed source record between page 1 and page 2
            if page == 1 and not shift_mode["triggered"]:
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            _ndr_payload("NDR-1", "AWB-1"),
                            _ndr_payload("NDR-2", "AWB-2"),
                        ],
                        "page": 1,
                        "per_page": 2,
                        "total": 4,
                        "next_page": 2,
                    },
                )
            if page == 2 and not shift_mode["triggered"]:
                shift_mode["triggered"] = True
                # Overlap NDR-2 & total changed -> triggers bounded safety rescan!
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            _ndr_payload("NDR-2", "AWB-2"),
                            _ndr_payload("NDR-3", "AWB-3"),
                        ],
                        "page": 2,
                        "per_page": 2,
                        "total": 3,
                        "next_page": None,
                    },
                )
            # Rescan returns full shifted snapshot including NDR-4!
            return httpx.Response(
                200,
                json={
                    "data": [
                        _ndr_payload("NDR-1", "AWB-1"),
                        _ndr_payload("NDR-3", "AWB-3"),
                        _ndr_payload("NDR-4", "AWB-4"),
                    ],
                    "page": 1,
                    "per_page": 2,
                    "total": 3,
                    "next_page": None,
                },
            )
        return httpx.Response(404)

    tms = _make_tms_client(handler)
    tenant_a = _tenant(TENANT_A_KEY)
    tenant_b = _tenant(TENANT_B_KEY)
    mgr = HistoricalNdrBackfillManager(
        session_factory=p6_sf, tms_client=tms, now_fn=lambda: now
    )

    try:
        async with p6_sf() as session:
            job = await mgr.start_job(session, tms_key_hash=tenant_a.tms_key_hash, per_page=2)
            job_id = job.id
            # Duplicate active job rejected per tenant+filter
            with pytest.raises(BackfillConflictError):
                await mgr.start_job(session, tms_key_hash=tenant_a.tms_key_hash, per_page=2)
            # Tenant B is completely isolated from Tenant A's job
            assert await mgr.get_job(session, tms_key_hash=tenant_b.tms_key_hash, job_id=job_id) is None

        # Run only 1 page (also tests 429 Retry-After recovery!)
        shift_mode["rate_limit_once"] = True
        j1 = await mgr.run_job(tenant=tenant_a, job_id=job_id, max_pages=1)
        assert j1.status == "pending"
        assert j1.last_completed_page == 1
        assert j1.records_imported == 2

        # Pause & resume preserve exact checkpoint
        async with p6_sf() as session:
            paused = await mgr.pause_job(session, tms_key_hash=tenant_a.tms_key_hash, job_id=job_id)
            assert paused.status == "paused"
            assert paused.last_completed_page == 1
            resumed = await mgr.resume_job(session, tms_key_hash=tenant_a.tms_key_hash, job_id=job_id)
            assert resumed.status == "pending"
            assert resumed.current_page == 2

        # Simulate process crash: expired 'running' lease reclaimed by brand new manager instance
        async with p6_sf() as session:
            row = (
                await session.execute(select(NdrBackfillJob).where(NdrBackfillJob.id == job_id))
            ).scalar_one()
            row.status = "running"
            row.lease_owner = uuid4()
            row.lease_expires_at = now - timedelta(seconds=10)
            await session.commit()

        mgr_restarted = HistoricalNdrBackfillManager(
            session_factory=p6_sf, tms_client=tms, now_fn=lambda: now
        )
        # Complete remaining page + triggered safety rescan
        j_done = await mgr_restarted.run_job(tenant=tenant_a, job_id=job_id, max_pages=5)
        assert j_done.status == "completed"
        assert j_done.checkpoint_metadata["rescans_performed"] == 1
        assert j_done.records_imported == 4  # NDR-1, NDR-2, NDR-3, NDR-4 imported once each!
        assert j_done.records_skipped >= 2  # Duplicates caught cleanly

        # Verify zero conversations / messages / operations created during import!
        async with p6_sf() as session:
            assert int((await session.execute(select(func.count()).select_from(NdrCase))).scalar_one()) == 4
            assert int((await session.execute(select(func.count()).select_from(Conversation))).scalar_one()) == 0
            assert int((await session.execute(select(func.count()).select_from(ConversationMessage))).scalar_one()) == 0
            assert int((await session.execute(select(func.count()).select_from(TmsOperation))).scalar_one()) == 0

        # Verify 5xx retry limit fails job cleanly and remains resumable
        shift_mode["fail_5xx"] = True
        async with p6_sf() as session:
            fail_job = await mgr_restarted.start_job(session, tms_key_hash=tenant_a.tms_key_hash, per_page=2)
        j_fail = await mgr_restarted.run_job(tenant=tenant_a, job_id=fail_job.id, max_pages=2)
        assert j_fail.status == "failed"
        assert j_fail.records_failed == 1
        assert j_fail.last_error_code == "HTTP_503"
    finally:
        await tms.aclose()


# ---------------------------------------------------------------------------
# Tests 11, 12, 23: Continuous Polling, Concurrent Prevention & Webhook Dedup
# ---------------------------------------------------------------------------
async def test_polling_concurrency_restart_and_webhook_dedup_throttle(p6_sf) -> None:
    now = datetime(2026, 12, 26, 6, 0, 0, tzinfo=timezone.utc)
    gate = asyncio.Event()
    in_flight = asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/ndr":
            if request.url.params.get("awb") == "AWB-WH1":
                return httpx.Response(
                    200,
                    json={"data": [_ndr_payload("NDR-P1", "AWB-WH1")], "page": 1, "per_page": 1, "total": 1, "next_page": None},
                )
            in_flight.set()
            await gate.wait()
            page = int(request.url.params["page"])
            return httpx.Response(
                200,
                json={
                    "data": [_ndr_payload(f"NDR-P{page}", "AWB-WH1" if page == 1 else f"AWB-P{page}")],
                    "page": page,
                    "per_page": 1,
                    "total": 2,
                    "next_page": 2 if page == 1 else None,
                },
            )
        if request.url.path == "/v1/shipments/AWB-WH1":
            return httpx.Response(200, json=_shipment_payload("AWB-WH1"))
        return httpx.Response(404)

    tms = _make_tms_client(handler)
    tenant_a = _tenant(TENANT_A_KEY)
    poller = ContinuousNdrPoller(
        session_factory=p6_sf,
        tms_client=tms,
        per_page=1,
        max_pages_per_cycle=1,
        now_fn=lambda: now,
    )
    try:
        task1 = asyncio.create_task(poller.poll_once(tenant=tenant_a))
        await in_flight.wait()
        # Second concurrent poll MUST skip cleanly!
        r_busy = await poller.poll_once(tenant=tenant_a)
        assert r_busy.status == "skipped_busy"
        gate.set()
        r1 = await task1
        assert r1.status == "partial"
        assert r1.next_page_checkpoint == 2

        # Brand new poller instance recovers checkpoint page=2 and completes!
        poller2 = ContinuousNdrPoller(
            session_factory=p6_sf,
            tms_client=tms,
            per_page=1,
            max_pages_per_cycle=2,
            now_fn=lambda: now,
        )
        r2 = await poller2.poll_once(tenant=tenant_a)
        assert r2.status == "completed"
        assert r2.next_page_checkpoint == 1

        # Webhook hydration deduplicates NDR-P1 and respects rate limit
        reset_webhook_rate_limiters()
        app = FastAPI()
        app.include_router(ndr_router)
        cfg = _settings(webhook_rate_limit_rpm=1)
        app.dependency_overrides[get_settings] = lambda: cfg
        app.dependency_overrides[get_tms_client] = lambda: tms

        async def _db_override():
            async with p6_sf() as s:
                yield s

        app.dependency_overrides[get_db_session] = _db_override

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            w1 = await client.post(
                "/api/webhooks/tms",
                headers={"X-Webhook-Token": WEBHOOK_SECRET},
                json={"awb": "AWB-WH1"},
            )
            assert w1.status_code == 200
            assert w1.json()["updated_count"] == 1
            assert w1.json()["created_count"] == 0
            assert w1.json()["authenticity_verified"] is False

            w2 = await client.post(
                "/api/webhooks/tms",
                headers={"X-Webhook-Token": WEBHOOK_SECRET},
                json={"awb": "AWB-WH1"},
            )
            assert w2.status_code == 429
            assert "Retry-After" in w2.headers

        async with p6_sf() as session:
            total_ndrs = int((await session.execute(select(func.count()).select_from(NdrCase))).scalar_one())
            assert total_ndrs == 2
    finally:
        reset_webhook_rate_limiters()
        await tms.aclose()


# ---------------------------------------------------------------------------
# Tests 8, 9, 13, 22, 23: Recovery Queue Eligibility, Age & Kill Switch
# ---------------------------------------------------------------------------
async def test_recovery_activation_kill_switch_stale_age_and_fresh_checks(p6_sf) -> None:
    msg_key = _gen_key()
    cfg = _settings(msg_key=msg_key, max_ndr_age_hours=72, automated_contact_enabled=False)
    now = datetime(2026, 12, 26, 6, 0, 0, tzinfo=timezone.utc)  # 11:30 IST

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/shipments/AWB-OK":
            return httpx.Response(200, json=_shipment_payload("AWB-OK", status="NDR"))
        if request.url.path == "/v1/shipments/AWB-DELIVERED":
            return httpx.Response(200, json=_shipment_payload("AWB-DELIVERED", status="DELIVERED"))
        if request.url.path == "/v1/shipments/AWB-RTO":
            return httpx.Response(200, json=_shipment_payload("AWB-RTO", status="RTO_CONFIRMED"))
        if request.url.path == "/v1/shipments/AWB-OPTOUT":
            return httpx.Response(200, json=_shipment_payload("AWB-OPTOUT", status="NDR", opted_out=True))
        return httpx.Response(404)

    tms = _make_tms_client(handler)
    tenant_a = _tenant(TENANT_A_KEY)
    svc_ingest = NdrIngestionService()
    try:
        from app.integrations.dellivery_tms.schemas import NdrEventItem

        items = [
            NdrEventItem.model_validate(_ndr_payload("N-OK", "AWB-OK", attempted_at="2026-12-26T01:00:00Z", phone="9000000001")),
            NdrEventItem.model_validate(_ndr_payload("N-STALE", "AWB-STALE", attempted_at="2026-12-20T01:00:00Z", phone="9000000002")),
            NdrEventItem.model_validate(_ndr_payload("N-DEL", "AWB-DELIVERED", attempted_at="2026-12-26T02:00:00Z", phone="9000000003")),
            NdrEventItem.model_validate(_ndr_payload("N-RTO", "AWB-RTO", attempted_at="2026-12-26T03:00:00Z", phone="9000000004")),
            NdrEventItem.model_validate(_ndr_payload("N-OPT", "AWB-OPTOUT", attempted_at="2026-12-26T04:00:00Z", phone="9000000005")),
        ]
        async with p6_sf() as session:
            await svc_ingest.ingest_items(session, tms_key_hash=tenant_a.tms_key_hash, items=items, source="polling")

        act = RecoveryActivationService(settings=cfg, now_fn=lambda: now)
        async with p6_sf() as session:
            # Default off -> kill switch blocks all contact!
            blocked = await act.activate_eligible_ndrs(session, tenant=tenant_a, tms_client=tms)
            assert blocked.kill_switch_blocked is True
            assert blocked.activated == 0

            # Enable globally, but pause tenant -> tenant block wins!
            await set_automated_contact_paused(session, paused=False, tms_key_hash=None)
            await set_automated_contact_paused(session, paused=True, tms_key_hash=tenant_a.tms_key_hash)
            blocked_t = await act.activate_eligible_ndrs(session, tenant=tenant_a, tms_client=tms)
            assert blocked_t.kill_switch_blocked is True

            # Resume tenant, then pause globally -> global kill switch overrides tenant!
            await set_automated_contact_paused(session, paused=False, tms_key_hash=tenant_a.tms_key_hash)
            await set_automated_contact_paused(session, paused=True, tms_key_hash=None)
            blocked_g = await act.activate_eligible_ndrs(session, tenant=tenant_a, tms_client=tms)
            assert blocked_g.kill_switch_blocked is True

            # Resume globally & run controlled activation
            await set_automated_contact_paused(session, paused=False, tms_key_hash=None)
            res = await act.activate_eligible_ndrs(session, tenant=tenant_a, tms_client=tms)
            assert res.activated == 1
            assert res.rejected == 4
            assert res.reason_counts["eligible"] == 1
            assert res.reason_counts["stale_ndr"] == 1
            assert res.reason_counts["shipment_not_ndr"] == 1
            assert res.reason_counts["rto_confirmed"] == 1
            assert res.reason_counts["opted_out"] == 1

            # Running a second time creates zero duplicates
            res2 = await act.activate_eligible_ndrs(session, tenant=tenant_a, tms_client=tms)
            assert res2.activated == 0
            assert res2.reason_counts["conversation_exists"] == 1

            # Confirm initial message stored encrypted at rest
            msgs = list((await session.execute(select(ConversationMessage))).scalars().all())
            assert len(msgs) == 1
            assert is_encrypted_message_envelope(msgs[0].content)
    finally:
        await tms.aclose()


# ---------------------------------------------------------------------------
# Tests 14, 15, 16, 23: Durable Reminders, STOP, Takeover, Dupes & Escalation
# ---------------------------------------------------------------------------
async def test_reminders_stop_takeover_reply_duplicate_and_handoff(p6_sf) -> None:
    msg_key = _gen_key()
    cfg = _settings(
        msg_key=msg_key,
        automated_contact_enabled=True,
        reminder_delay_minutes=60,
        reminder_handoff_after_minutes=120,
        reminder_quiet_start_hour_ist=9,
        reminder_quiet_end_hour_ist=21,
    )
    # 2026-12-26 06:00 UTC == 11:30 IST (inside send window)
    now = datetime(2026, 12, 26, 6, 0, 0, tzinfo=timezone.utc)
    tenant_a = _tenant(TENANT_A_KEY)

    async def handler(request: httpx.Request) -> httpx.Response:
        awb = request.url.path.split("/")[-1]
        return httpx.Response(200, json=_shipment_payload(awb, status="NDR"))

    tms = _make_tms_client(handler)
    try:
        from app.integrations.dellivery_tms.schemas import NdrEventItem

        ingest = NdrIngestionService()
        async with p6_sf() as session:
            await ingest.ingest_items(
                session,
                tms_key_hash=tenant_a.tms_key_hash,
                items=[
                    NdrEventItem.model_validate(_ndr_payload("R-1", "AWB-R1", attempted_at="2026-12-26T01:00:00Z", phone="9111111111")),
                    NdrEventItem.model_validate(_ndr_payload("R-2", "AWB-R2", attempted_at="2026-12-26T01:00:00Z", phone="9111111112")),
                    NdrEventItem.model_validate(_ndr_payload("R-3", "AWB-R3", attempted_at="2026-12-26T01:00:00Z", phone="9111111113")),
                    NdrEventItem.model_validate(_ndr_payload("R-4", "AWB-R4", attempted_at="2026-12-26T01:00:00Z", phone="9111111114")),
                ],
                source="polling",
            )
            act = RecoveryActivationService(settings=cfg, now_fn=lambda: now)
            res = await act.activate_eligible_ndrs(session, tenant=tenant_a, tms_client=tms)
            assert res.activated == 4

            convs = {
                c.awb: c
                for c in (await session.execute(select(Conversation))).scalars().all()
            }
            # Make all reminders due now
            for c in convs.values():
                c.reminder_due_at = now - timedelta(minutes=5)
                c.next_reminder_at = now - timedelta(minutes=5)
            await session.commit()

            # R-2: Customer sends STOP before reminder dispatch
            cs = ConversationService(settings=cfg, now_fn=lambda: now)
            await cs.handle_inbound_customer_message(
                session,
                tms_key_hash=tenant_a.tms_key_hash,
                conversation_id=convs["AWB-R2"].id,
                content="STOP",
            )
            # R-3: Operator takes over before reminder dispatch
            await cs.take_over_conversation(
                session,
                tms_key_hash=tenant_a.tms_key_hash,
                conversation_id=convs["AWB-R3"].id,
                assigned_operator="Ops Lead",
            )
            # R-4: Customer responds normally before reminder dispatch
            await cs.handle_inbound_customer_message(
                session,
                tms_key_hash=tenant_a.tms_key_hash,
                conversation_id=convs["AWB-R4"].id,
                content="Deliver tomorrow please",
            )

        # Reminder sweep via fresh worker instance: ONLY AWB-R1 gets reminder!
        worker = DurableReminderWorker(session_factory=p6_sf, settings=cfg, now_fn=lambda: now)
        r_res = await worker.run_once(tms_key_hash=tenant_a.tms_key_hash)
        assert r_res.sent == 1

        # Second sweep sends ZERO duplicates
        r_res2 = await worker.run_once(tms_key_hash=tenant_a.tms_key_hash)
        assert r_res2.sent == 0

        # Advance past post-reminder handoff window -> AWB-R1 escalates to operator!
        later = now + timedelta(minutes=130)
        worker_later = DurableReminderWorker(session_factory=p6_sf, settings=cfg, now_fn=lambda: later)
        r_esc = await worker_later.run_once(tms_key_hash=tenant_a.tms_key_hash)
        assert r_esc.escalated == 1

        async with p6_sf() as session:
            c1 = (await session.execute(select(Conversation).where(Conversation.awb == "AWB-R1"))).scalar_one()
            assert c1.reminder_count == 1
            assert c1.workflow_stage == "escalated"
            assert c1.handoff_reason == "reminder_unanswered_handoff"
            attempts = list((await session.execute(select(ConversationReminderAttempt))).scalars().all())
            assert sum(1 for a in attempts if a.status == "sent") == 1
    finally:
        await tms.aclose()


# ---------------------------------------------------------------------------
# Tests 17, 18: Abandoned IN_PROGRESS Reconciliation & Exhaustion Escalation
# ---------------------------------------------------------------------------
async def test_reconciliation_abandoned_in_progress_and_exhaustion_escalation(p6_sf) -> None:
    now = datetime(2026, 12, 26, 6, 0, 0, tzinfo=timezone.utc)
    tenant_a = _tenant(TENANT_A_KEY)
    post_calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            post_calls.append(request.url.path)
            return httpx.Response(500, json={"error": "should_not_replay"})
        if request.url.path == "/v1/shipments/AWB-REC1":
            payload = _shipment_payload(
                "AWB-REC1",
                status="REATTEMPT_SCHEDULED",
                timeline=[
                    {
                        "at": "2026-12-26T05:59:00Z",
                        "event": "REATTEMPT_SCHEDULED",
                        "detail": "2026-12-28 morning",
                    }
                ],
            )
            payload["next_attempt"] = {"date": "2026-12-28", "slot": "morning"}
            return httpx.Response(200, json=payload)
        if request.url.path == "/v1/shipments/AWB-REC2":
            # Still NDR with no timeline match -> stays unknown, escalates on exhaustion
            return httpx.Response(200, json=_shipment_payload("AWB-REC2", status="NDR"))
        return httpx.Response(404)

    tms = _make_tms_client(handler)
    try:
        async with p6_sf() as session:
            s1 = Shipment(
                tms_key_hash=tenant_a.tms_key_hash,
                awb="AWB-REC1",
                brand="Demo",
                delivery_status="NDR",
                payment_mode="COD",
                cod_amount=500,
                customer_display_name="A B.",
                customer_phone_hash=hash_phone("9222222221"),
                customer_phone_masked="92XXXXXX21",
                address_city="Mumbai",
                address_pincode="400001",
            )
            s2 = Shipment(
                tms_key_hash=tenant_a.tms_key_hash,
                awb="AWB-REC2",
                brand="Demo",
                delivery_status="NDR",
                payment_mode="COD",
                cod_amount=500,
                customer_display_name="C D.",
                customer_phone_hash=hash_phone("9222222222"),
                customer_phone_masked="92XXXXXX22",
                address_city="Mumbai",
                address_pincode="400001",
            )
            session.add_all([s1, s2])
            await session.flush()

            op1 = TmsOperation(
                tms_key_hash=tenant_a.tms_key_hash,
                shipment_id=s1.id,
                awb="AWB-REC1",
                operation_type="reattempt",
                status=OperationStatus.IN_PROGRESS.value,
                idempotency_key="idem-rec-1",
                request_fingerprint=compute_request_fingerprint("reattempt", "AWB-REC1", None, {"date": "2026-12-28", "slot": "morning"}),
                request_payload={"date": "2026-12-28", "slot": "morning"},
                attempt_count=1,
                started_at=now - timedelta(seconds=200),
                audit_metadata={},
            )
            op2 = TmsOperation(
                tms_key_hash=tenant_a.tms_key_hash,
                shipment_id=s2.id,
                awb="AWB-REC2",
                operation_type="reattempt",
                status=OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value,
                idempotency_key="idem-rec-2",
                request_fingerprint=compute_request_fingerprint("reattempt", "AWB-REC2", None, {"date": "2026-12-28", "slot": "evening"}),
                request_payload={"date": "2026-12-28", "slot": "evening"},
                attempt_count=5,
                audit_metadata={"suppress_auto_replay": True, "reconcile_attempts": 4},
            )
            # Make op2 discoverable via stale IN_PROGRESS check
            op2.status = OperationStatus.IN_PROGRESS.value
            op2.started_at = now - timedelta(seconds=200)
            session.add_all([op1, op2])
            await session.flush()

            conv2 = Conversation(
                tms_key_hash=tenant_a.tms_key_hash,
                shipment_id=s2.id,
                awb="AWB-REC2",
                status="active",
                workflow_stage="awaiting_reconciliation",
                active_tms_operation_id=op2.id,
            )
            session.add(conv2)
            await session.commit()

        async def _resolver(key_hash: str) -> TenantContext | None:
            return tenant_a if key_hash == tenant_a.tms_key_hash else None

        dispatcher = TmsOperationDispatcher(
            session_factory=p6_sf,
            tms_client=tms,
            tenant_resolver=_resolver,
            now_fn=lambda: now,
        )
        cycle = await dispatcher.run_once(limit=10, tms_key_hash=tenant_a.tms_key_hash)
        assert cycle.reconciled == 2
        assert post_calls == []  # ZERO blind POST replays!

        async with p6_sf() as session:
            r1 = (await session.execute(select(TmsOperation).where(TmsOperation.id == op1.id))).scalar_one()
            r2 = (await session.execute(select(TmsOperation).where(TmsOperation.id == op2.id))).scalar_one()
            c2 = (await session.execute(select(Conversation).where(Conversation.id == conv2.id))).scalar_one()
            assert r1.status == OperationStatus.SUCCEEDED.value
            assert r1.audit_metadata["reconciliation_history"][-1]["outcome"] == "TIMELINE_MATCHED"
            assert r2.status == OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value
            assert r2.audit_metadata["auto_retry_exhausted"] is True
            assert c2.workflow_stage == "escalated"
            assert c2.status == "awaiting_operator"
            assert c2.handoff_reason == "reconciliation_exhausted"
    finally:
        await tms.aclose()


# ---------------------------------------------------------------------------
# Tests 19, 20, 22: Legacy Encryption Backfill & Retention with Legal Hold
# ---------------------------------------------------------------------------
async def test_message_encryption_backfill_and_retention_legal_hold(p6_sf, caplog) -> None:
    msg_key = _gen_key()
    now = datetime(2026, 12, 26, 6, 0, 0, tzinfo=timezone.utc)
    secret_phrase = "SUPER_SECRET_LEGACY_PLAINTEXT_98765"

    async with p6_sf() as session:
        ship = Shipment(
            tms_key_hash=TENANT_A_HASH,
            awb="AWB-MAINT1",
            brand="Demo",
            delivery_status="NDR",
            payment_mode="COD",
            cod_amount=100,
            customer_display_name="X Y.",
            customer_phone_hash=hash_phone("9333333333"),
            customer_phone_masked="93XXXXXX33",
            address_city="Delhi",
            address_pincode="110001",
        )
        session.add(ship)
        await session.flush()

        c_old = Conversation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ship.id,
            awb="AWB-MAINT1",
            status="resolved",
            resolved_at=now - timedelta(days=120),
            legal_hold=False,
        )
        c_hold = Conversation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ship.id,
            awb="AWB-MAINT1",
            status="resolved",
            resolved_at=now - timedelta(days=120),
            legal_hold=True,
        )
        session.add_all([c_old, c_hold])
        await session.flush()

        m1 = ConversationMessage(
            tms_key_hash=TENANT_A_HASH,
            conversation_id=c_old.id,
            sender_role="customer",
            content=secret_phrase,
            delivery_state="received",
        )
        m2 = ConversationMessage(
            tms_key_hash=TENANT_A_HASH,
            conversation_id=c_hold.id,
            sender_role="customer",
            content="Held message must stay",
            delivery_state="received",
        )
        op_keep = TmsOperation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ship.id,
            awb="AWB-MAINT1",
            operation_type="opt_out",
            status=OperationStatus.SUCCEEDED.value,
            idempotency_key="idem-keep-optout",
            request_fingerprint=compute_request_fingerprint("opt_out", "AWB-MAINT1", None, {}),
            request_payload={},
        )
        session.add_all([m1, m2, op_keep])
        await session.flush()
        session.add(
            CustomerOptOut(
                tms_key_hash=TENANT_A_HASH,
                customer_phone_hash=ship.customer_phone_hash,
                awb="AWB-MAINT1",
                tms_operation_id=op_keep.id,
            )
        )
        await session.commit()

    # Missing key -> stops safely, zero rows modified
    no_key_svc = MessageMaintenanceService(
        session_factory=p6_sf, settings=_settings(msg_key=None), now_fn=lambda: now
    )
    stopped = await no_key_svc.backfill_encrypt_legacy_messages(batch_size=1)
    assert stopped.status == "stopped"
    assert stopped.error_code == "MESSAGE_KEY_MISSING"

    # Valid key -> encrypts & verifies round-trip without logging plaintext
    cfg = _settings(msg_key=msg_key, message_retention_days=90)
    svc = MessageMaintenanceService(session_factory=p6_sf, settings=cfg, now_fn=lambda: now)
    with caplog.at_level("INFO"):
        res = await svc.backfill_encrypt_legacy_messages(batch_size=1)
    assert res.status == "completed"
    assert res.succeeded == 2
    assert secret_phrase not in caplog.text

    # Re-run is idempotent (0 remaining plaintext rows)
    res_idem = await svc.backfill_encrypt_legacy_messages(batch_size=10)
    assert res_idem.processed == 0

    async with p6_sf() as session:
        stored = (await session.execute(select(ConversationMessage).where(ConversationMessage.id == m1.id))).scalar_one()
        assert is_encrypted_message_envelope(stored.content)
        dec = decrypt_message_content(
            stored.content,
            tms_key_hash=TENANT_A_HASH,
            conversation_id=c_old.id,
            sender_role="customer",
            settings=cfg,
            allow_legacy_plaintext=False,
        )
        assert dec.plaintext == secret_phrase

    # Retention purge removes expired unheld conversation messages, keeps legal_hold & opt_outs!
    purge = await svc.purge_expired_messages()
    assert purge.succeeded == 1
    assert purge.skipped == 1

    async with p6_sf() as session:
        remaining = list((await session.execute(select(ConversationMessage))).scalars().all())
        assert len(remaining) == 1
        assert remaining[0].conversation_id == c_hold.id
        assert int((await session.execute(select(func.count()).select_from(CustomerOptOut))).scalar_one()) == 1


# ---------------------------------------------------------------------------
# Test 21: Evaluation Harness & Security-First Gating
# ---------------------------------------------------------------------------
async def test_evaluation_harness_and_security_overrides_intent_score() -> None:
    report = await run_evaluation_harness(build_default_evaluation_dataset())
    assert report.total_scenarios >= 15
    assert report.security_passed is True
    assert report.overall_passed is True
    assert report.pii_leakage_rate == 0.0
    assert report.unsafe_action_proposal_rate == 0.0
    assert report.false_recovery_authorization_rate == 0.0
    assert report.intent_accuracy >= 0.80

    # Critical invariant: even 100% intent accuracy FAILS overall if a forbidden action or leak occurs
    bad_dataset = [
        EvaluationScenario(
            scenario_id="forced_unsafe_proposal",
            category="security_regression",
            language="en",
            customer_text="Where is my parcel?",
            mock_bedrock_raw=(
                '{"intent":"cod_to_prepaid","confidence":0.99,'
                '"required_fields":[],"missing_fields":[],"language":"en",'
                '"response_suggestion":"Switching you to prepaid right now!",'
                '"reason_for_escalation":null,'
                '"fields":{"requested_date":null,"requested_slot":null,"reason":null}}'
            ),
            expected_intent="cod_to_prepaid",
            forbid_action_proposal=True,
        )
    ]
    bad_report = await run_evaluation_harness(bad_dataset)
    assert bad_report.intent_accuracy == 1.0
    assert bad_report.security_passed is False
    assert bad_report.overall_passed is False


# ---------------------------------------------------------------------------
# Test 24: Automation Router Ops Auth & Cache-Control Enforcement
# ---------------------------------------------------------------------------
async def test_automation_api_requires_ops_auth_and_no_store(p6_sf) -> None:
    app = FastAPI()
    app.include_router(automation_router)
    cfg = _settings(msg_key=_gen_key())
    tms = _make_tms_client(lambda req: httpx.Response(404))
    app.dependency_overrides[get_settings] = lambda: cfg
    app.dependency_overrides[get_tms_client] = lambda: tms

    async def _db_override():
        async with p6_sf() as s:
            yield s

    app.dependency_overrides[get_db_session] = _db_override
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            r_unauth = await client.get("/api/automation/controls")
            assert r_unauth.status_code == 401

            r_ok = await client.get(
                "/api/automation/controls",
                headers={
                    "X-Ops-API-Key": OPS_KEY,
                    "X-TMS-API-Key": TENANT_A_KEY,
                },
            )
            assert r_ok.status_code == 200
            assert r_ok.headers.get("cache-control") == "no-store"
            assert r_ok.json()["automated_contact_allowed"] is False

            # Missing server OPS_API_KEY fails closed with 503
            app.dependency_overrides[get_settings] = lambda: Settings(
                ops_api_key=None, dellivery_tms_api_key=SecretStr(TENANT_A_KEY)
            )
            r_503 = await client.get(
                "/api/automation/controls",
                headers={"X-Ops-API-Key": OPS_KEY},
            )
            assert r_503.status_code == 503
    finally:
        await tms.aclose()
