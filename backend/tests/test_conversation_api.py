"""Integration, security, and cross-tenant isolation tests for Conversation APIs (Stage 4B.3A).

Runs against the isolated test database (`parcelresq_test`) with zero live TMS
calls, zero LLM calls, and zero modifications to development DB records.
"""

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import create_engine_and_sessionmaker, get_db_session
from app.features.auth.security import hash_operator_password
from app.features.conversations.service import ConversationService
from app.features.ndr.models import NdrCase, Shipment
from app.main import create_app
from app.shared.security import hash_api_key

BACKEND_DIR = Path(__file__).resolve().parents[1]
TENANT_A_TMS_KEY = "tms_conv_api_tenant_a_0001"
TENANT_B_TMS_KEY = "tms_conv_api_tenant_b_0002"
TENANT_A_HASH = hash_api_key(TENANT_A_TMS_KEY)
TENANT_B_HASH = hash_api_key(TENANT_B_TMS_KEY)
OPS_INTERNAL_KEY = "ops_conv_api_internal_0001"
AUTH_SECRET_A = "tenant-a-operator-auth-secret-minimum-32-chars"
AUTH_SECRET_B = "tenant-b-operator-auth-secret-minimum-32-chars"
OP_A_PASSWORD = "TenantAOperatorPass!2026"
OP_B_PASSWORD = "TenantBOperatorPass!2026"
OP_A_HASH = hash_operator_password(OP_A_PASSWORD, salt=b"op_a_test_salt_16")
OP_B_HASH = hash_operator_password(OP_B_PASSWORD, salt=b"op_b_test_salt_16")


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


@pytest.fixture(scope="module")
def api_migrated_db_url() -> str:
    test_url = _build_test_db_url()
    asyncio.run(_ensure_test_database(test_url))
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", test_url)
    alembic_command.upgrade(cfg, "head")
    return test_url


@pytest.fixture()
async def db_session_factory(api_migrated_db_url: str):
    engine, session_factory = create_engine_and_sessionmaker(api_migrated_db_url)
    async with session_factory() as session:
        await session.execute(
            text(
                "TRUNCATE TABLE conversation_notes, conversation_messages, "
                "conversations, customer_opt_outs, tms_operations, ndr_cases, shipments CASCADE"
            )
        )
        await session.commit()
    try:
        yield session_factory
    finally:
        await engine.dispose()


def _mount_tenant_app(session_factory, *, tenant_key_hash: str, username: str, display_name: str, password_hash: str, secret: str, operator_id: str):
    app = create_app()
    effective_settings = Settings(
        operator_auth_secret=SecretStr(secret),
        demo_operator_id=operator_id,
        demo_operator_username=username,
        demo_operator_display_name=display_name,
        demo_operator_password_hash=SecretStr(password_hash),
        demo_operator_tenant_key_hash=tenant_key_hash,
        ops_api_key=SecretStr(OPS_INTERNAL_KEY),
    )

    async def override_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_settings] = lambda: effective_settings
    app.dependency_overrides[get_db_session] = override_db
    return app


async def _seed_ndr(
    session_factory,
    *,
    tms_key_hash: str,
    awb: str,
    ndr_id: str,
    language: str = "hi",
) -> tuple[UUID, UUID]:
    async with session_factory() as session:
        ship = Shipment(
            tms_key_hash=tms_key_hash,
            awb=awb,
            brand="ParcelBrand",
            delivery_status="NDR",
            payment_mode="COD",
            cod_amount=1499,
            customer_display_name="R*** M***",
            customer_phone_hash=hash_api_key(f"ph_{awb}_{tms_key_hash[:6]}"),
            customer_phone_masked="+91 ******4321",
            address_city="Bengaluru",
            address_pincode="560038",
            items_summary=[{"sku": "SKU-9", "qty": 1}],
        )
        session.add(ship)
        await session.flush()

        ndr = NdrCase(
            shipment_id=ship.id,
            tms_key_hash=tms_key_hash,
            ndr_id=ndr_id,
            awb=awb,
            reason_code="ADDRESS_ISSUE",
            courier_remark="Incomplete landmark",
            attempt_no=2,
            attempted_at=datetime.now(timezone.utc),
            preferred_language=language,
            ndr_status="open",
            ingestion_source="polling",
        )
        session.add(ndr)
        await session.commit()
        return ship.id, ndr.id


async def _login(client: httpx.AsyncClient, username: str, password: str) -> str:
    resp = await client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    assert resp.status_code == 200
    return resp.json()["access_token"]


async def test_unauthenticated_and_ops_only_requests_rejected_on_all_conversation_routes(
    db_session_factory,
) -> None:
    app = _mount_tenant_app(
        db_session_factory,
        tenant_key_hash=TENANT_A_HASH,
        username="alice.ops",
        display_name="Alice Ops",
        password_hash=OP_A_HASH,
        secret=AUTH_SECRET_A,
        operator_id="op-a",
    )
    fake_id = uuid4()
    protected_calls = [
        ("GET", "/api/conversations", None),
        ("POST", "/api/conversations", {"ndr_case_id": str(fake_id)}),
        ("GET", f"/api/conversations/{fake_id}", None),
        ("GET", f"/api/conversations/{fake_id}/messages", None),
        ("POST", f"/api/conversations/{fake_id}/messages", {"content": "hi"}),
        ("GET", f"/api/conversations/{fake_id}/notes", None),
        ("POST", f"/api/conversations/{fake_id}/notes", {"note": "internal"}),
        ("POST", f"/api/conversations/{fake_id}/takeover", None),
        ("POST", f"/api/conversations/{fake_id}/release", None),
        ("POST", f"/api/conversations/{fake_id}/resolve", None),
    ]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        for method, path, body in protected_calls:
            unauth = await client.request(method, path, json=body)
            assert unauth.status_code == 401, f"{method} {path} accepted unauthenticated"

            ops_only = await client.request(
                method,
                path,
                headers={
                    "X-Ops-API-Key": OPS_INTERNAL_KEY,
                    "X-TMS-API-Key": TENANT_A_TMS_KEY,
                },
                json=body,
            )
            assert ops_only.status_code == 401, f"{method} {path} accepted shared OPS_API_KEY"


async def test_full_authenticated_conversation_workflow_and_api_rules(
    db_session_factory,
) -> None:
    app = _mount_tenant_app(
        db_session_factory,
        tenant_key_hash=TENANT_A_HASH,
        username="alice.ops",
        display_name="Alice Ops",
        password_hash=OP_A_HASH,
        secret=AUTH_SECRET_A,
        operator_id="op-a",
    )
    ship_1, ndr_1 = await _seed_ndr(
        db_session_factory, tms_key_hash=TENANT_A_HASH, awb="DLV_API_1", ndr_id="NDR_API_1"
    )
    _ship_2, ndr_2 = await _seed_ndr(
        db_session_factory, tms_key_hash=TENANT_A_HASH, awb="DLV_API_2", ndr_id="NDR_API_2"
    )

    service = ConversationService()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        tok_a = await _login(client, "alice.ops", OP_A_PASSWORD)
        auth_headers = {"Authorization": f"Bearer {tok_a}"}

        # Create from NDR derives shipment_id and awb; repeats return 200 without duplicating
        forged_create = await client.post(
            "/api/conversations",
            headers=auth_headers,
            json={"ndr_case_id": str(ndr_1), "shipment_id": str(uuid4()), "awb": "FORGED"},
        )
        assert forged_create.status_code == 422

        created_resp = await client.post(
            "/api/conversations",
            headers=auth_headers,
            json={"ndr_case_id": str(ndr_1)},
        )
        assert created_resp.status_code == 201
        conv1 = created_resp.json()
        assert conv1["created"] is True
        assert conv1["shipment_id"] == str(ship_1)
        assert conv1["awb"] == "DLV_API_1"
        assert "customer_token_hash" not in conv1
        assert "tms_key_hash" not in conv1

        dup_resp = await client.post(
            "/api/conversations",
            headers=auth_headers,
            json={"ndr_case_id": str(ndr_1)},
        )
        assert dup_resp.status_code == 200
        assert dup_resp.json()["created"] is False
        assert dup_resp.json()["id"] == conv1["id"]

        conv2_resp = await client.post(
            "/api/conversations",
            headers=auth_headers,
            json={"ndr_case_id": str(ndr_2)},
        )
        assert conv2_resp.status_code == 201
        conv2_id = conv2_resp.json()["id"]

        # Seed inbound customer message directly via service to check chronological retrieval & unread count
        async with db_session_factory() as session:
            await service.persist_customer_message(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=UUID(conv1["id"]),
                content="Mera landmark near metro station hai",
                language="hinglish",
            )
            # Set synthetic token hash in DB to verify API never leaks it
            await session.execute(
                text(
                    "UPDATE conversations SET customer_token_hash = :th WHERE id = :cid"
                ),
                {"th": hash_api_key("cust_secret_99"), "cid": UUID(conv1["id"])},
            )
            await session.commit()

        # List filtering + pagination + invalid filter 400
        list_resp = await client.get(
            "/api/conversations?awb=DLV_API_1&page=1&per_page=10",
            headers=auth_headers,
        )
        assert list_resp.status_code == 200
        assert list_resp.json()["total"] == 1
        assert list_resp.json()["items"][0]["id"] == conv1["id"]

        bad_filter = await client.get(
            "/api/conversations?status=invalid_enum", headers=auth_headers
        )
        assert bad_filter.status_code == 400

        # Takeover -> blocks automated assistant, persists operator identity, releases cleanly
        forged_takeover = await client.post(
            f"/api/conversations/{conv1['id']}/takeover",
            headers=auth_headers,
            json={"assigned_operator": "Fake Admin"},
        )
        assert forged_takeover.status_code == 422

        take_resp = await client.post(
            f"/api/conversations/{conv1['id']}/takeover", headers=auth_headers
        )
        assert take_resp.status_code == 200
        assert take_resp.json()["human_takeover"] is True
        assert take_resp.json()["assigned_operator"] == "Alice Ops"

        taken_filter = await client.get(
            "/api/conversations?human_takeover=true", headers=auth_headers
        )
        assert taken_filter.status_code == 200
        assert [row["id"] for row in taken_filter.json()["items"]] == [conv1["id"]]

        # Operator reply with Idempotency-Key -> initializes as 'sending', replay returns 200, conflict returns 409
        msg_resp = await client.post(
            f"/api/conversations/{conv1['id']}/messages",
            headers={**auth_headers, "Idempotency-Key": "op-reply-1"},
            json={"content": "Updated your landmark. Next delivery attempt tomorrow.", "language": "en"},
        )
        assert msg_resp.status_code == 201
        msg_json = msg_resp.json()
        assert msg_json["created"] is True
        assert msg_json["sender_role"] == "operator"
        assert msg_json["delivery_state"] == "sending"
        assert msg_json["attributed_operator_id"] == "op-a"
        assert msg_json["attributed_operator_name"] == "Alice Ops"

        msg_replay = await client.post(
            f"/api/conversations/{conv1['id']}/messages",
            headers={**auth_headers, "Idempotency-Key": "op-reply-1"},
            json={"content": "Updated your landmark. Next delivery attempt tomorrow.", "language": "en"},
        )
        assert msg_replay.status_code == 200
        assert msg_replay.json()["created"] is False
        assert msg_replay.json()["id"] == msg_json["id"]

        msg_conflict = await client.post(
            f"/api/conversations/{conv1['id']}/messages",
            headers={**auth_headers, "Idempotency-Key": "op-reply-1"},
            json={"content": "Changed content on same key", "language": "en"},
        )
        assert msg_conflict.status_code == 409

        # Add internal note -> author_label derived strictly from authenticated operator; never mixed into messages
        forged_note = await client.post(
            f"/api/conversations/{conv1['id']}/notes",
            headers=auth_headers,
            json={"note": "Check PIN", "author_label": "Impersonated"},
        )
        assert forged_note.status_code == 422

        note_resp = await client.post(
            f"/api/conversations/{conv1['id']}/notes",
            headers=auth_headers,
            json={"note": "Private internal hub check for DLV_API_1"},
        )
        assert note_resp.status_code == 201
        assert note_resp.json()["author_label"] == "Alice Ops"

        notes_list = await client.get(
            f"/api/conversations/{conv1['id']}/notes", headers=auth_headers
        )
        assert notes_list.status_code == 200
        assert len(notes_list.json()["items"]) == 1
        assert "Private internal hub check" in notes_list.text

        msgs_list = await client.get(
            f"/api/conversations/{conv1['id']}/messages?limit=10&offset=0",
            headers=auth_headers,
        )
        assert msgs_list.status_code == 200
        assert [m["sender_role"] for m in msgs_list.json()["items"]] == ["customer", "operator"]
        assert "Private internal hub check" not in msgs_list.text

        detail_resp = await client.get(
            f"/api/conversations/{conv1['id']}", headers=auth_headers
        )
        assert detail_resp.status_code == 200
        assert "Private internal hub check" not in detail_resp.text
        assert hash_api_key("cust_secret_99") not in detail_resp.text
        assert TENANT_A_TMS_KEY not in detail_resp.text

        # Release takeover & resolve conversation -> terminal state rejects messages/notes cleanly
        rel_resp = await client.post(
            f"/api/conversations/{conv1['id']}/release", headers=auth_headers
        )
        assert rel_resp.status_code == 200
        assert rel_resp.json()["human_takeover"] is False
        assert rel_resp.json()["assigned_operator"] is None

        res_resp = await client.post(
            f"/api/conversations/{conv1['id']}/resolve", headers=auth_headers
        )
        assert res_resp.status_code == 200
        assert res_resp.json()["status"] == "resolved"
        assert res_resp.json()["resolved_at"] is not None

        assert (
            await client.post(
                f"/api/conversations/{conv1['id']}/messages",
                headers=auth_headers,
                json={"content": "Should fail after resolved"},
            )
        ).status_code == 400
        assert (
            await client.post(
                f"/api/conversations/{conv1['id']}/notes",
                headers=auth_headers,
                json={"note": "Should fail after resolved"},
            )
        ).status_code == 400
        assert (
            await client.post(
                f"/api/conversations/{conv1['id']}/resolve", headers=auth_headers
            )
        ).status_code == 400

        # Ensure second conversation still active and isolated
        assert (
            await client.get(
                "/api/conversations?status=active", headers=auth_headers
            )
        ).json()["items"][0]["id"] == conv2_id


async def test_cross_tenant_isolation_and_forged_header_defense(
    db_session_factory,
) -> None:
    """Tenant A cannot inspect or mutate Tenant B records, even with forged tenant/operator headers."""
    app_a = _mount_tenant_app(
        db_session_factory,
        tenant_key_hash=TENANT_A_HASH,
        username="alice.ops",
        display_name="Alice Ops",
        password_hash=OP_A_HASH,
        secret=AUTH_SECRET_A,
        operator_id="op-a",
    )
    app_b = _mount_tenant_app(
        db_session_factory,
        tenant_key_hash=TENANT_B_HASH,
        username="bob.ops",
        display_name="Bob Ops",
        password_hash=OP_B_HASH,
        secret=AUTH_SECRET_B,
        operator_id="op-b",
    )

    _, ndr_a = await _seed_ndr(
        db_session_factory, tms_key_hash=TENANT_A_HASH, awb="DLV_ISO_A", ndr_id="NDR_ISO_A"
    )
    _, ndr_b = await _seed_ndr(
        db_session_factory, tms_key_hash=TENANT_B_HASH, awb="DLV_ISO_B", ndr_id="NDR_ISO_B"
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_b), base_url="http://tenant-b"
    ) as client_b:
        tok_b = await _login(client_b, "bob.ops", OP_B_PASSWORD)
        b_headers = {"Authorization": f"Bearer {tok_b}"}
        create_b = await client_b.post(
            "/api/conversations", headers=b_headers, json={"ndr_case_id": str(ndr_b)}
        )
        assert create_b.status_code == 201
        conv_b_id = create_b.json()["id"]
        assert (
            await client_b.post(
                f"/api/conversations/{conv_b_id}/messages",
                headers=b_headers,
                json={"content": "Tenant B confidential reply"},
            )
        ).status_code == 201
        assert (
            await client_b.post(
                f"/api/conversations/{conv_b_id}/notes",
                headers=b_headers,
                json={"note": "Tenant B confidential note"},
            )
        ).status_code == 201

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_a), base_url="http://tenant-a"
    ) as client_a:
        tok_a = await _login(client_a, "alice.ops", OP_A_PASSWORD)
        forged_headers = {
            "Authorization": f"Bearer {tok_a}",
            "X-TMS-API-Key": TENANT_B_TMS_KEY,
            "X-Tenant-Id": TENANT_B_HASH,
            "X-Operator-Id": "op-b",
        }

        # Create Tenant A conversation so Tenant A has real data
        create_a = await client_a.post(
            "/api/conversations",
            headers=forged_headers,
            json={"ndr_case_id": str(ndr_a)},
        )
        assert create_a.status_code == 201

        # Tenant A list returns only Tenant A, ignoring forged Tenant B headers
        list_a = await client_a.get("/api/conversations", headers=forged_headers)
        assert list_a.status_code == 200
        assert [row["awb"] for row in list_a.json()["items"]] == ["DLV_ISO_A"]
        assert "Tenant B" not in list_a.text

        # Tenant A cannot create from Tenant B NDR (404, never leaks ownership)
        cross_create = await client_a.post(
            "/api/conversations",
            headers=forged_headers,
            json={"ndr_case_id": str(ndr_b)},
        )
        assert cross_create.status_code == 404

        # Tenant A cannot access or mutate Tenant B conversation, messages, or notes
        cross_attempts = [
            ("GET", f"/api/conversations/{conv_b_id}", None),
            ("GET", f"/api/conversations/{conv_b_id}/messages", None),
            ("POST", f"/api/conversations/{conv_b_id}/messages", {"content": "hijack"}),
            ("GET", f"/api/conversations/{conv_b_id}/notes", None),
            ("POST", f"/api/conversations/{conv_b_id}/notes", {"note": "hijack"}),
            ("POST", f"/api/conversations/{conv_b_id}/takeover", None),
            ("POST", f"/api/conversations/{conv_b_id}/release", None),
            ("POST", f"/api/conversations/{conv_b_id}/resolve", None),
        ]
        for method, path, body in cross_attempts:
            resp = await client_a.request(
                method, path, headers=forged_headers, json=body
            )
            assert resp.status_code == 404, f"Expected 404 on {method} {path}, got {resp.status_code}"
            assert "Tenant B" not in resp.text
            assert TENANT_B_HASH not in resp.text
