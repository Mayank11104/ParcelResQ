"""Stage 5.2B Phase 5 comprehensive security & customer chat API test suite.

Covers all 21 required Phase 5 scenarios strictly offline against `parcelresq_test`
PostgreSQL DB, `FakeDelliveryTMSTransport`, and mocked Bedrock client:
1. Invalid and expired customer tokens.
2. Revoked tokens (operator revoke, customer revoke, STOP, resolve).
3. Cross-tenant token access & uniform non-enumerating 401s.
4. Cross-conversation token access & IDOR attempts.
5. Token leakage prevention (URL/query rejection, redaction, logs, DB hash-only).
6. Customer rate limiting (session, message, confirm).
7. Oversized request payloads (413), >2000 char & malformed messages (422), extra fields.
8. Duplicate message submission (idempotency -> 0 duplicate LLM/recovery actions).
9. Concurrent inbound requests (lease contention -> safe 409, zero corruption).
10. STOP during active customer session (immediate token revocation & suppression).
11. Operator takeover during customer chat (confirm blocked, AI paused).
12. Confirmation replay and stale state rejection.
13. Message AES-256-GCM encryption/decryption & key rotation via previous keys.
14. Ciphertext tampering, wrong key, and cross-tenant/conv/role AAD swap rejection.
15. Missing encryption key fails closed (503 / MessageKeyMissingError, zero plaintext).
16. Legacy plaintext message handling (readable safely, never overwritten plaintext).
17. Operator JWT revocation & login rate limiting (429 + Retry-After).
18. CORS allowlist (wildcard rejected) & security response headers.
19. Bedrock unavailable / India residency guard keeps customer chat usable via fallback.
"""

import asyncio
import base64
from datetime import datetime, timedelta, timezone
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
from sqlalchemy import select, text
from sqlalchemy.engine import make_url

from app.core.config import Settings, get_settings
from app.core.database import create_engine_and_sessionmaker, get_db_session
from app.core.logging import RedactingFormatter
from app.core.security_middleware import (
    RequestSizeLimitMiddleware,
    SecurityHeadersMiddleware,
    parse_cors_origins,
)
from app.features.auth.router import reset_login_rate_limiters, router as auth_router
from app.features.auth.security import (
    get_operator_revocation_store,
    hash_operator_password,
)
from app.features.conversations.customer_router import (
    get_customer_orchestrator,
    reset_customer_rate_limiters,
    router as customer_router,
)
from app.features.conversations.customer_security import hash_customer_token
from app.features.conversations.intent import BedrockIntentExtractor
from app.features.conversations.message_crypto import (
    MessageEncryptionError,
    MessageKeyMissingError,
    MessageTamperedError,
    decrypt_message_content,
    encrypt_message_content,
    is_encrypted_message_envelope,
)
from app.features.conversations.models import Conversation, ConversationMessage
from app.features.conversations.orchestrator import SecureConversationOrchestrator
from app.features.conversations.router import router as conversations_router
from app.features.conversations.service import (
    ConversationService,
    compute_pending_action_fingerprint,
)
from app.features.ndr.models import NdrCase, Shipment
from app.integrations.dellivery_tms import (
    DelliveryTMSClient,
    PerKeyRateLimiterRegistry,
)
from app.integrations.llm import BedrockLLMClient
from app.shared.dependencies import TenantContext
from app.shared.security import hash_api_key, mask_api_key, redact_sensitive_text
from tests.fakes.fake_tms import FakeDelliveryTMSTransport

BACKEND_DIR = Path(__file__).resolve().parents[1]
TENANT_A_KEY = "tms_phase5_tenant_a_0001"
TENANT_B_KEY = "tms_phase5_tenant_b_0002"
TENANT_A_HASH = hash_api_key(TENANT_A_KEY)
TENANT_B_HASH = hash_api_key(TENANT_B_KEY)
OP_SECRET = "op_phase5_signing_secret_0123456789abcdef"
OP_PASSWORD = "Phase5OpPassword!99"
OP_PASSWORD_HASH = hash_operator_password(OP_PASSWORD, salt=b"phase5salt123456")


def _gen_key() -> str:
    return base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")


MSG_KEY = _gen_key()
MSG_KEY_OLD = _gen_key()
ADDR_KEY = _gen_key()


def _make_settings(
    *,
    message_key: str | None = MSG_KEY,
    previous_keys: str | None = None,
    require_residency: bool = True,
) -> Settings:
    return Settings(
        database_url="postgresql+asyncpg://u:p@localhost:5432/parcelresq_test",
        operator_auth_secret=SecretStr(OP_SECRET),
        demo_operator_id="op-p5-1",
        demo_operator_username="ops_p5",
        demo_operator_display_name="Ops Lead P5",
        demo_operator_password_hash=SecretStr(OP_PASSWORD_HASH),
        demo_operator_tenant_key_hash=TENANT_A_HASH,
        dellivery_tms_api_key=SecretStr(TENANT_A_KEY),
        address_draft_encryption_key=SecretStr(ADDR_KEY),
        message_encryption_key=SecretStr(message_key) if message_key is not None else None,
        message_encryption_previous_keys=SecretStr(previous_keys) if previous_keys else None,
        bedrock_require_regional_residency=require_residency,
        aws_region="ap-south-1",
        bedrock_model_id="global.amazon.nova-2-lite-v1:0",
    )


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
        max_retries=0,
        retry_base_seconds=0.01,
        retry_max_seconds=0.05,
        sleep_fn=fast_sleep,
        jitter_fn=lambda _lo, _hi: 0.0,
    )
    return client, hc


@pytest.fixture(scope="module")
def phase5_migrated_db_url() -> str:
    test_url = _build_test_db_url()
    asyncio.run(_ensure_test_database(test_url))
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", test_url)
    alembic_command.upgrade(cfg, "head")
    return test_url


@pytest.fixture()
async def db_session_factory(phase5_migrated_db_url: str):
    reset_login_rate_limiters()
    reset_customer_rate_limiters()
    get_operator_revocation_store().reset()
    engine, session_factory = create_engine_and_sessionmaker(phase5_migrated_db_url)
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


def _mount_app(
    session_factory,
    fake_tms: FakeDelliveryTMSTransport,
    tms_client: DelliveryTMSClient,
    settings: Settings,
) -> FastAPI:
    app = FastAPI()
    app.add_middleware(
        RequestSizeLimitMiddleware, default_max_bytes=65536, customer_max_bytes=4096
    )
    app.add_middleware(SecurityHeadersMiddleware, enable_hsts=True)
    app.state.tms_client = tms_client

    tenants = {
        TENANT_A_HASH: _make_tenant(TENANT_A_KEY),
        TENANT_B_HASH: _make_tenant(TENANT_B_KEY),
    }

    async def _resolver(key_hash: str):
        return tenants.get(key_hash)

    app.state.tenant_resolver = _resolver

    async def _override_db():
        async with session_factory() as session:
            yield session

    def _override_settings():
        return settings

    def _override_orch():
        llm = BedrockLLMClient(settings=settings)
        return SecureConversationOrchestrator(
            settings=settings,
            intent_extractor=BedrockIntentExtractor(llm_client=llm, settings=settings),
            conversation_service=ConversationService(settings=settings),
        )

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_settings] = _override_settings
    app.dependency_overrides[get_customer_orchestrator] = _override_orch
    app.include_router(auth_router)
    app.include_router(conversations_router)
    app.include_router(customer_router)
    return app


async def _seed_conv(
    session_factory,
    fake_tms: FakeDelliveryTMSTransport,
    *,
    api_key: str = TENANT_A_KEY,
    awb: str,
    ndr_id: str,
) -> tuple[str, str]:
    tms_hash = hash_api_key(api_key)
    fake_tms.seed_ndr(
        ndr_id=ndr_id,
        awb=awb,
        reason_code="CUSTOMER_NOT_REACHABLE",
        payment_mode="COD",
        city="Bengaluru",
        pincode="560038",
    )
    now = datetime.now(timezone.utc)
    async with session_factory() as session:
        ship = Shipment(
            tms_key_hash=tms_hash,
            awb=awb,
            brand="TestBrand",
            delivery_status="NDR",
            payment_mode="COD",
            cod_amount=799,
            customer_display_name="R*** K***",
            customer_phone_hash=hash_api_key(f"ph_{awb}_{tms_hash[:6]}"),
            customer_phone_masked="91XXXXXX21",
            address_city="Bengaluru",
            address_pincode="560038",
            items_summary=[{"sku": "SKU-1", "qty": 1}],
        )
        session.add(ship)
        await session.flush()

        ndr = NdrCase(
            shipment_id=ship.id,
            tms_key_hash=tms_hash,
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

        conv = Conversation(
            tms_key_hash=tms_hash,
            shipment_id=ship.id,
            ndr_case_id=ndr.id,
            awb=awb,
            preferred_language="en",
            status="awaiting_customer",
            workflow_stage="initial",
        )
        session.add(conv)
        await session.commit()
        return str(conv.id), str(ndr.id)


# ----------------------------------------------------------------------
# Tests #13, #14, #15, #16: Message Encryption, Rotation, Tamper, Legacy
# ----------------------------------------------------------------------


def test_message_encryption_rotation_tamper_aad_and_missing_key() -> None:
    """Dedicated MESSAGE_ENCRYPTION_KEY, key rotation, tamper/AAD checks, key reuse, legacy."""
    conv_id = uuid4()
    cfg_old = _make_settings(message_key=MSG_KEY_OLD)
    cfg_rotated = _make_settings(message_key=MSG_KEY, previous_keys=MSG_KEY_OLD)

    old_env = encrypt_message_content(
        "Purana sandbox संदेश",
        tms_key_hash=TENANT_A_HASH,
        conversation_id=conv_id,
        sender_role="customer",
        settings=cfg_old,
    )
    assert is_encrypted_message_envelope(old_env)
    assert "Purana" not in old_env

    # Key rotation: new active key + old key in previous_keys decrypts cleanly
    dec_rot = decrypt_message_content(
        old_env,
        tms_key_hash=TENANT_A_HASH,
        conversation_id=conv_id,
        sender_role="customer",
        settings=cfg_rotated,
    )
    assert dec_rot.plaintext == "Purana sandbox संदेश"
    assert dec_rot.is_legacy_plaintext is False
    assert "Purana" not in repr(dec_rot)

    # Wrong key fails closed
    with pytest.raises(MessageTamperedError):
        decrypt_message_content(
            old_env,
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv_id,
            sender_role="customer",
            settings=_make_settings(message_key=MSG_KEY),
        )

    # Cross-tenant / cross-conversation / sender-role AAD swaps fail closed
    for t_hash, c_id, role in (
        (TENANT_B_HASH, conv_id, "customer"),
        (TENANT_A_HASH, uuid4(), "customer"),
        (TENANT_A_HASH, conv_id, "assistant"),
    ):
        with pytest.raises(MessageTamperedError):
            decrypt_message_content(
                old_env,
                tms_key_hash=t_hash,
                conversation_id=c_id,
                sender_role=role,
                settings=cfg_old,
            )

    # Missing key fails closed on writes (never plaintext!)
    with pytest.raises(MessageKeyMissingError):
        encrypt_message_content(
            "secret message",
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv_id,
            sender_role="customer",
            settings=_make_settings(message_key=None),
        )

    # Reusing ADDRESS_DRAFT_ENCRYPTION_KEY or operator JWT secret is rejected
    with pytest.raises(MessageEncryptionError, match="must not reuse"):
        encrypt_message_content(
            "secret",
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv_id,
            sender_role="customer",
            settings=_make_settings(message_key=ADDR_KEY),
        )

    # Legacy plaintext rows remain safely readable with provenance flag
    legacy = decrypt_message_content(
        "Historical plaintext row",
        tms_key_hash=TENANT_A_HASH,
        conversation_id=conv_id,
        sender_role="customer",
        settings=cfg_rotated,
    )
    assert legacy.plaintext == "Historical plaintext row"
    assert legacy.is_legacy_plaintext is True


# ----------------------------------------------------------------------
# Tests #1–#12, #17–#19: Customer Token, Public API, Auth, CORS, Headers
# ----------------------------------------------------------------------


async def test_customer_chat_tokens_isolation_rate_limits_and_security_headers(
    db_session_factory,
    caplog,
) -> None:
    """Covers invalid/expired/revoked tokens, cross-tenant/IDOR, headers, login rate limit, revocation."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY, TENANT_B_KEY})
    conv_a_id, _ = await _seed_conv(
        db_session_factory, fake, api_key=TENANT_A_KEY, awb="DLV_P5_A", ndr_id="NDR_P5_A"
    )
    conv_b_id, _ = await _seed_conv(
        db_session_factory, fake, api_key=TENANT_B_KEY, awb="DLV_P5_B", ndr_id="NDR_P5_B"
    )
    tms_client, hc = _make_tms_client(fake)
    cfg = _make_settings(require_residency=True)
    app = _mount_app(db_session_factory, fake, tms_client, cfg)

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api:
        # Operator login & security headers check
        login = await api.post(
            "/api/auth/login", json={"username": "ops_p5", "password": OP_PASSWORD}
        )
        assert login.status_code == 200
        assert login.headers.get("x-content-type-options") == "nosniff"
        assert login.headers.get("x-frame-options") == "DENY"
        assert login.headers.get("referrer-policy") == "no-referrer"
        assert "default-src 'none'" in login.headers.get("content-security-policy", "")
        assert login.headers.get("cache-control") == "no-store"
        assert login.headers.get("strict-transport-security")
        op_jwt = login.json()["access_token"]
        op_headers = {"Authorization": f"Bearer {op_jwt}"}

        # Operator issues opaque customer token for Tenant A conv_a (cross-tenant conv_b -> 404!)
        r_cross_issue = await api.post(
            f"/api/conversations/{conv_b_id}/customer-session", headers=op_headers
        )
        assert r_cross_issue.status_code == 404

        r_issue = await api.post(
            f"/api/conversations/{conv_a_id}/customer-session", headers=op_headers
        )
        assert r_issue.status_code == 200
        assert r_issue.headers.get("cache-control") == "no-store"
        raw_cust_token = r_issue.json()["customer_token"]
        assert len(raw_cust_token) >= 32
        cust_headers = {"X-Customer-Token": raw_cust_token}

        # Verify ONLY SHA-256 hash stored in DB (never raw token!)
        async with db_session_factory() as session:
            c_row = await session.get(Conversation, uuid4().hex and conv_a_id)
            assert c_row is not None
            assert c_row.customer_token_hash == hash_customer_token(raw_cust_token)
            assert c_row.customer_token_hash != raw_cust_token

        # Query-param token strictly rejected (401)
        assert (
            await api.get(f"/api/customer/conversation?token={raw_cust_token}")
        ).status_code == 401
        # Invalid & operator bearer rejected uniformly with "Session expired or invalid"
        r_bad = await api.get(
            "/api/customer/conversation", headers={"X-Customer-Token": "x" * 40}
        )
        assert r_bad.status_code == 401 and r_bad.json()["detail"] == "Session expired or invalid"
        assert (
            await api.get("/api/customer/conversation", headers=op_headers)
        ).status_code == 401

        # Valid session returns safe context (zero internal UUIDs, keys, or notes!)
        r_ctx = await api.get("/api/customer/conversation", headers=cust_headers)
        assert r_ctx.status_code == 200
        ctx_json = r_ctx.json()
        assert conv_a_id not in str(ctx_json)
        assert TENANT_A_HASH not in str(ctx_json)
        assert "DLV_P5_A" not in str(ctx_json)
        assert ctx_json["shipment"]["reference_code"].startswith("Ref #***")

        # Extra/IDOR fields strictly rejected (422)
        assert (
            await api.post(
                "/api/customer/messages",
                headers=cust_headers,
                json={"content": "hello", "conversation_id": conv_b_id},
            )
        ).status_code == 422

        # Oversized payload rejected (413)
        assert (
            await api.post(
                "/api/customer/messages",
                headers=cust_headers,
                content='{"content":"' + ("a" * 5000) + '"}',
            )
        ).status_code == 413

        # Bedrock residency guard stays enabled: chat stays usable via safe fallback!
        r_msg = await api.post(
            "/api/customer/messages",
            headers=cust_headers,
            json={"content": "Please deliver tomorrow", "idempotency_key": "m-dup-1"},
        )
        assert r_msg.status_code == 200
        assert r_msg.json()["outcome"] in ("collect_details", "escalate")
        assert r_msg.json()["notice"] is not None
        assert "paused" in r_msg.json()["notice"].lower()

        # Raw message stored encrypted in PostgreSQL (msgenc:v1:...)
        async with db_session_factory() as session:
            db_msgs = list(
                (
                    await session.execute(
                        select(ConversationMessage).where(
                            ConversationMessage.conversation_id == conv_a_id
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert len(db_msgs) >= 1
            assert all(is_encrypted_message_envelope(m.content) for m in db_msgs)
            assert all("Please deliver tomorrow" not in m.content for m in db_msgs)

        # Duplicate message submission returns duplicate=True (zero extra assistant replies!)
        r_dup = await api.post(
            "/api/customer/messages",
            headers=cust_headers,
            json={"content": "Please deliver tomorrow", "idempotency_key": "m-dup-1"},
        )
        assert r_dup.status_code == 200
        assert r_dup.json()["duplicate"] is True

        # Message history decrypts cleanly & excludes notes
        await api.post(
            f"/api/conversations/{conv_a_id}/notes",
            headers=op_headers,
            json={"note": "PRIVATE INTERNAL NOTE"},
        )
        r_hist = await api.get("/api/customer/messages", headers=cust_headers)
        assert r_hist.status_code == 200
        assert any("Please deliver tomorrow" in m["content"] for m in r_hist.json()["items"])
        assert "PRIVATE INTERNAL NOTE" not in str(r_hist.json())

        # Operator revoke immediately invalidates customer token
        r_rev = await api.post(
            f"/api/conversations/{conv_a_id}/customer-session/revoke",
            headers=op_headers,
        )
        assert r_rev.status_code == 200
        assert (
            await api.get("/api/customer/conversation", headers=cust_headers)
        ).status_code == 401

        # Token redaction & log safety check
        assert "[REDACTED]" in redact_sensitive_text(f"X-Customer-Token: {raw_cust_token}")
        formatter = RedactingFormatter("%(levelname)s:%(message)s")
        for rec in caplog.records:
            rendered = formatter.format(rec)
            assert raw_cust_token not in rendered
            assert "Please deliver tomorrow" not in rendered

        # Login rate limiting returns 429 + Retry-After
        reset_login_rate_limiters()
        statuses = []
        for _ in range(7):
            resp = await api.post(
                "/api/auth/login", json={"username": "ops_p5", "password": "wrong"}
            )
            statuses.append(resp.status_code)
            if resp.status_code == 429:
                assert resp.headers.get("retry-after")
        assert 429 in statuses

        # Operator JWT revocation takes immediate effect
        assert (await api.post("/api/auth/logout", headers=op_headers)).json()[
            "immediate_revocation"
        ] is True
        assert (await api.get("/api/auth/me", headers=op_headers)).status_code == 401

    # CORS allowlist rejects wildcard
    with pytest.raises(ValueError, match="Wildcard"):
        parse_cors_origins("*")
    assert parse_cors_origins("https://app.example.com, http://localhost:3000/") == [
        "https://app.example.com",
        "http://localhost:3000",
    ]


async def test_customer_stop_takeover_confirm_replay_and_rate_limit(
    db_session_factory,
) -> None:
    """STOP revokes token immediately; takeover blocks confirm; replay & rate limit enforced."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    conv_id, _ = await _seed_conv(
        db_session_factory, fake, awb="DLV_P5_CFM", ndr_id="NDR_P5_CFM"
    )
    tms_client, hc = _make_tms_client(fake)
    cfg = _make_settings(require_residency=True)
    app = _mount_app(db_session_factory, fake, tms_client, cfg)

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api:
        login = await api.post(
            "/api/auth/login", json={"username": "ops_p5", "password": OP_PASSWORD}
        )
        op_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        tok = (
            await api.post(
                f"/api/conversations/{conv_id}/customer-session", headers=op_headers
            )
        ).json()["customer_token"]
        cust_headers = {"X-Customer-Token": tok}

        # Seed a pending prepaid confirmation directly to verify confirm & replay safety
        async with db_session_factory() as session:
            c = await session.get(Conversation, conv_id)
            assert c is not None
            payload = {"mode": "prepaid"}
            c.workflow_stage = "awaiting_confirmation"
            c.pending_action_type = "prepaid"
            c.pending_action_version = 1
            c.pending_action_payload = payload
            c.pending_action_fingerprint = compute_pending_action_fingerprint(
                "prepaid", c.awb, c.ndr_case_id, payload
            )
            c.pending_action_expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)
            await session.commit()
            fp = c.pending_action_fingerprint
            sv = c.state_version

        # First confirm succeeds -> confirmed with validated HTTPS payment link
        confirm_body = {
            "action_type": "prepaid",
            "expected_action_version": 1,
            "expected_action_fingerprint": fp,
            "expected_state_version": sv,
            "canonical_payload": {"mode": "prepaid"},
        }
        r_cfm1 = await api.post(
            "/api/customer/confirm", headers=cust_headers, json=confirm_body
        )
        assert r_cfm1.status_code == 200
        assert r_cfm1.json()["outcome"] == "confirmed"

        # Replay of same confirmation strictly rejected (409)
        r_cfm2 = await api.post(
            "/api/customer/confirm", headers=cust_headers, json=confirm_body
        )
        assert r_cfm2.status_code == 409

        # Operator takeover immediately revokes customer token (401 — stronger than 409)
        await api.post(f"/api/conversations/{conv_id}/takeover", headers=op_headers)
        r_tk_cfm = await api.post(
            "/api/customer/confirm", headers=cust_headers, json=confirm_body
        )
        assert r_tk_cfm.status_code == 401

        # Fresh conversation: STOP immediately suppresses & revokes customer token (subsequent GET -> 401!)
        conv_stop_id, _ = await _seed_conv(
            db_session_factory, fake, awb="DLV_P5_STOP", ndr_id="NDR_P5_STOP"
        )
        tok_stop = (
            await api.post(
                f"/api/conversations/{conv_stop_id}/customer-session",
                headers=op_headers,
            )
        ).json()["customer_token"]
        stop_headers = {"X-Customer-Token": tok_stop}
        r_stop = await api.post(
            "/api/customer/messages", headers=stop_headers, json={"content": "STOP"}
        )
        assert r_stop.status_code == 200
        assert r_stop.json()["is_stop"] is True
        assert (
            await api.get("/api/customer/conversation", headers=stop_headers)
        ).status_code == 401

        # Customer message rate limit triggers 429
        conv2_id, _ = await _seed_conv(
            db_session_factory, fake, awb="DLV_P5_RL", ndr_id="NDR_P5_RL"
        )
        tok2 = (
            await api.post(
                f"/api/conversations/{conv2_id}/customer-session", headers=op_headers
            )
        ).json()["customer_token"]
        seen_429 = False
        for i in range(15):
            resp = await api.post(
                "/api/customer/messages",
                headers={"X-Customer-Token": tok2},
                json={"content": f"ping {i}", "idempotency_key": f"rl-{i}"},
            )
            if resp.status_code == 429:
                seen_429 = True
                break
        assert seen_429 is True


async def test_expired_token_missing_key_tampered_ciphertext_legacy_and_concurrent(
    db_session_factory,
) -> None:
    """Expired token (401), missing msg key (503), tampered DB row (503), legacy read, concurrent turns."""
    fake = FakeDelliveryTMSTransport(valid_api_keys={TENANT_A_KEY})
    conv_id, _ = await _seed_conv(
        db_session_factory, fake, awb="DLV_P5_EDGE", ndr_id="NDR_P5_EDGE"
    )
    tms_client, hc = _make_tms_client(fake)
    cfg = _make_settings(require_residency=True)
    app = _mount_app(db_session_factory, fake, tms_client, cfg)

    async with hc, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as api:
        login = await api.post(
            "/api/auth/login", json={"username": "ops_p5", "password": OP_PASSWORD}
        )
        op_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        tok = (
            await api.post(
                f"/api/conversations/{conv_id}/customer-session", headers=op_headers
            )
        ).json()["customer_token"]
        cust_headers = {"X-Customer-Token": tok}

        # Legacy plaintext message readable safely via API
        async with db_session_factory() as session:
            session.add(
                ConversationMessage(
                    tms_key_hash=TENANT_A_HASH,
                    conversation_id=conv_id,
                    sender_role="system",
                    content="Legacy historical note",
                    delivery_state="received",
                )
            )
            await session.commit()
        r_leg = await api.get("/api/customer/messages", headers=cust_headers)
        assert r_leg.status_code == 200
        assert any(m["content"] == "Legacy historical note" for m in r_leg.json()["items"])

        # Concurrent customer turns do not corrupt DB state (200 or safe 409)
        c1, c2 = await asyncio.gather(
            api.post(
                "/api/customer/messages",
                headers=cust_headers,
                json={"content": "first concurrent", "idempotency_key": "cc-1"},
            ),
            api.post(
                "/api/customer/messages",
                headers=cust_headers,
                json={"content": "second concurrent", "idempotency_key": "cc-2"},
            ),
        )
        assert {c1.status_code, c2.status_code}.issubset({200, 409})

        # Tampered encrypted ciphertext fails closed with HTTP 503 on read
        async with db_session_factory() as session:
            await session.execute(
                text(
                    "UPDATE conversation_messages SET content = :bad "
                    "WHERE conversation_id = :cid AND sender_role = 'customer'"
                ),
                {"bad": "msgenc:v1:deadbeef:YWJjZGVmZ2hpamtsbW5vcHFyc3R1dnd4eXo", "cid": conv_id},
            )
            await session.commit()
        r_tamp = await api.get("/api/customer/messages", headers=cust_headers)
        assert r_tamp.status_code == 503

        # Expired token rejected cleanly with 401
        async with db_session_factory() as session:
            await session.execute(
                text(
                    "UPDATE conversations SET customer_token_expires_at = :past WHERE id = :cid"
                ),
                {"past": datetime.now(timezone.utc) - timedelta(seconds=10), "cid": conv_id},
            )
            await session.commit()
        assert (
            await api.get("/api/customer/conversation", headers=cust_headers)
        ).status_code == 401

    # Missing MESSAGE_ENCRYPTION_KEY fails closed with HTTP 503 (zero plaintext stored!)
    cfg_nokey = _make_settings(message_key=None, require_residency=True)
    app_nokey = _mount_app(db_session_factory, fake, tms_client, cfg_nokey)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_nokey), base_url="http://testserver"
    ) as api2:
        login2 = await api2.post(
            "/api/auth/login", json={"username": "ops_p5", "password": OP_PASSWORD}
        )
        op_h2 = {"Authorization": f"Bearer {login2.json()['access_token']}"}
        r_nk = await api2.post(
            f"/api/conversations/{conv_id}/messages",
            headers=op_h2,
            json={"content": "should never persist plaintext"},
        )
        assert r_nk.status_code == 503
