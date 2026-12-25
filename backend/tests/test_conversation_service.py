"""Integration and concurrency tests for Stage 4B.2 Conversation Repository & Service.

Uses the isolated PostgreSQL test database (`parcelresq_test`) only.
Zero live TMS calls, APIs, LLMs, or development DB mutations.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from sqlalchemy import text
from sqlalchemy.engine import make_url

from app.core.config import Settings
from app.core.database import create_engine_and_sessionmaker
from app.features.conversations import repository as conv_repo
from app.features.conversations.exceptions import (
    ConversationConflictError,
    ConversationNotFoundError,
    ConversationValidationError,
    InvalidConversationTransitionError,
)
from app.features.conversations.models import (
    MAX_MESSAGE_CONTENT_LENGTH,
    MAX_NOTE_LENGTH,
    Conversation,
)
from app.features.conversations.schemas import CustomerConversationView
from app.features.conversations.service import (
    ConversationService,
    build_safe_message_preview,
)
from app.features.ndr.models import NdrCase, Shipment
from app.shared.security import hash_api_key

BACKEND_DIR = Path(__file__).resolve().parents[1]
TENANT_A_HASH = hash_api_key("tms_stage4b2_tenant_a_0001")
TENANT_B_HASH = hash_api_key("tms_stage4b2_tenant_b_0002")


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
def conv_service_migrated_db_url() -> str:
    test_url = _build_test_db_url()
    asyncio.run(_ensure_test_database(test_url))
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", test_url)
    alembic_command.upgrade(cfg, "head")
    return test_url


@pytest.fixture()
async def db_session_factory(conv_service_migrated_db_url: str):
    engine, session_factory = create_engine_and_sessionmaker(
        conv_service_migrated_db_url
    )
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


async def _seed_ndr(
    session_factory,
    *,
    tms_key_hash: str,
    awb: str,
    ndr_id: str,
    preferred_language: str | None = "hi",
) -> tuple[UUID, UUID]:
    async with session_factory() as session:
        shipment = (
            await session.execute(
                text(
                    "SELECT id FROM shipments WHERE tms_key_hash = :tk AND awb = :awb"
                ),
                {"tk": tms_key_hash, "awb": awb},
            )
        ).scalar_one_or_none()
        if shipment is None:
            ship_obj = Shipment(
                tms_key_hash=tms_key_hash,
                awb=awb,
                brand="TestBrand",
                delivery_status="NDR",
                payment_mode="COD",
                cod_amount=1250,
                customer_display_name="A*** S***",
                customer_phone_hash=hash_api_key(f"ph_{awb}_{tms_key_hash[:6]}"),
                customer_phone_masked="+91 ******4321",
                address_city="Bengaluru",
                address_pincode="560038",
                items_summary=[{"sku": "SKU-42", "qty": 1}],
            )
            session.add(ship_obj)
            await session.flush()
            shipment_id = ship_obj.id
        else:
            shipment_id = shipment

        ndr = NdrCase(
            shipment_id=shipment_id,
            tms_key_hash=tms_key_hash,
            ndr_id=ndr_id,
            awb=awb,
            reason_code="COD_NOT_READY",
            courier_remark="Cash not ready",
            attempt_no=1,
            attempted_at=datetime.now(timezone.utc),
            preferred_language=preferred_language,
            ndr_status="open",
            ingestion_source="polling",
        )
        session.add(ndr)
        await session.commit()
        return shipment_id, ndr.id


# ----------------------------------------------------------------------
# 1. Repository & Creation / Derivation / Pagination Tests
# ----------------------------------------------------------------------


async def test_repository_and_service_creation_derives_shipment_awb_and_pagination(
    db_session_factory,
) -> None:
    """Create conversation from NDR case, derive shipment_id/awb, paginate deterministically, isolate cross-tenant."""
    service = ConversationService()
    ship_a1, ndr_a1 = await _seed_ndr(
        db_session_factory,
        tms_key_hash=TENANT_A_HASH,
        awb="DLV_SVC_1",
        ndr_id="NDR_SVC_1",
        preferred_language="hi",
    )
    ship_a2, ndr_a2 = await _seed_ndr(
        db_session_factory,
        tms_key_hash=TENANT_A_HASH,
        awb="DLV_SVC_2",
        ndr_id="NDR_SVC_2",
        preferred_language=None,
    )
    _ship_b, ndr_b = await _seed_ndr(
        db_session_factory,
        tms_key_hash=TENANT_B_HASH,
        awb="DLV_SVC_B",
        ndr_id="NDR_SVC_B",
        preferred_language="ta",
    )

    async with db_session_factory() as session:
        conv1, created1 = await service.create_conversation_from_ndr(
            session, tms_key_hash=TENANT_A_HASH, ndr_case_id=ndr_a1
        )
        assert created1 is True
        assert conv1.shipment_id == ship_a1
        assert conv1.awb == "DLV_SVC_1"
        assert conv1.preferred_language == "hi"
        assert conv1.status == "active"

        # Repeating creation returns existing row rather than duplicate
        conv1_dup, created1_dup = await service.create_conversation_from_ndr(
            session, tms_key_hash=TENANT_A_HASH, ndr_case_id=ndr_a1
        )
        assert created1_dup is False
        assert conv1_dup.id == conv1.id

        # Preferred language null on NDR safely defaults to 'en'
        conv2, created2 = await service.create_conversation_from_ndr(
            session, tms_key_hash=TENANT_A_HASH, ndr_case_id=ndr_a2
        )
        assert created2 is True
        assert conv2.shipment_id == ship_a2
        assert conv2.preferred_language == "en"

        # Nonexistent NDR case raises ConversationNotFoundError
        with pytest.raises(ConversationNotFoundError):
            await service.create_conversation_from_ndr(
                session, tms_key_hash=TENANT_A_HASH, ndr_case_id=uuid4()
            )

        # Cross-tenant NDR case raises ConversationNotFoundError (tenant A cannot create for tenant B's NDR)
        with pytest.raises(ConversationNotFoundError):
            await service.create_conversation_from_ndr(
                session, tms_key_hash=TENANT_A_HASH, ndr_case_id=ndr_b
            )

        # Tenant B conversation stays invisible to Tenant A
        conv_b, _ = await service.create_conversation_from_ndr(
            session, tms_key_hash=TENANT_B_HASH, ndr_case_id=ndr_b
        )
        with pytest.raises(ConversationNotFoundError):
            await service.get_conversation_by_id(
                session, tms_key_hash=TENANT_A_HASH, conversation_id=conv_b.id
            )
        with pytest.raises(ConversationNotFoundError):
            await service.get_conversation_by_ndr_case_id(
                session, tms_key_hash=TENANT_A_HASH, ndr_case_id=ndr_b
            )

        # Add message on conv1 so conv1 sorts before conv2 by last_message_at
        await service.persist_customer_message(
            session,
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv1.id,
            content="Need delivery tomorrow",
            language="en",
        )

        page1 = await service.list_conversations(
            session, tms_key_hash=TENANT_A_HASH, page=1, per_page=1
        )
        page2 = await service.list_conversations(
            session, tms_key_hash=TENANT_A_HASH, page=2, per_page=1
        )
        assert page1.total == 2
        assert len(page1.items) == 1
        assert page1.items[0].id == conv1.id
        assert len(page2.items) == 1
        assert page2.items[0].id == conv2.id

        # Repository lookup checks
        fetched_by_ndr = await conv_repo.get_conversation_by_ndr_case_id(
            session, tms_key_hash=TENANT_A_HASH, ndr_case_id=ndr_a1
        )
        assert fetched_by_ndr is not None and fetched_by_ndr.id == conv1.id


# ----------------------------------------------------------------------
# 2. Message Rules, Ordering, Idempotency & Preview Masking Tests
# ----------------------------------------------------------------------


async def test_message_persistence_ordering_validation_and_idempotency(
    db_session_factory,
) -> None:
    """Verify role rules, preview masking, ordering, validation, and idempotency conflicts."""
    service = ConversationService()
    _, ndr_a = await _seed_ndr(
        db_session_factory,
        tms_key_hash=TENANT_A_HASH,
        awb="DLV_MSG_1",
        ndr_id="NDR_MSG_1",
    )

    async with db_session_factory() as session:
        conv, _ = await service.create_conversation_from_ndr(
            session, tms_key_hash=TENANT_A_HASH, ndr_case_id=ndr_a
        )

        # Assistant outbound reply defaults to 'sending' (never synthetic 'sent')
        m1, c1 = await service.persist_assistant_message(
            session,
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv.id,
            content="Namaste! Shall we reattempt tomorrow?",
            language="hinglish",
            idempotency_key="out-asst-1",
        )
        assert c1 is True
        assert m1.sender_role == "assistant"
        assert m1.delivery_state == "sending"

        # Confirming delivery without external reference is rejected
        with pytest.raises(ConversationValidationError):
            await service.persist_assistant_message(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv.id,
                content="Should fail",
                delivery_state="sent",
            )
        with pytest.raises(ConversationValidationError):
            await service.mark_message_delivery_state(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv.id,
                message_id=m1.id,
                delivery_state="sent",
                external_confirmation_ref="",
            )

        # Explicit external confirmation transitions sending -> sent
        confirmed = await service.mark_message_delivery_state(
            session,
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv.id,
            message_id=m1.id,
            delivery_state="sent",
            external_confirmation_ref="wamid.HBgMOTE5ODc2NTQzMjEw",
        )
        assert confirmed.delivery_state == "sent"

        # Customer inbound message increments unread_operator_count and masks PII in preview
        m2, c2 = await service.persist_customer_message(
            session,
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv.id,
            content="Call +91 9876543210 or https://pay.example/x?token=secret Bearer tms_abc123456",
            language="en",
            idempotency_key="in-cust-1",
        )
        assert c2 is True
        assert m2.delivery_state == "received"

        detail = await service.get_conversation_by_id(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv.id
        )
        assert detail.conversation.unread_operator_count == 1
        assert detail.conversation.status == "awaiting_operator"
        assert detail.conversation.last_message_preview is not None
        assert "9876543210" not in detail.conversation.last_message_preview
        assert "token=secret" not in detail.conversation.last_message_preview
        assert "tms_abc123456" not in detail.conversation.last_message_preview
        assert "91XXXXXXXX10" in detail.conversation.last_message_preview

        # Idempotent replay returns identical message without double-counting unread
        m2_replay, c2_replay = await service.persist_customer_message(
            session,
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv.id,
            content="Call +91 9876543210 or https://pay.example/x?token=secret Bearer tms_abc123456",
            language="en",
            idempotency_key="in-cust-1",
        )
        assert c2_replay is False
        assert m2_replay.id == m2.id
        detail_after_replay = await service.get_conversation_by_id(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv.id
        )
        assert detail_after_replay.conversation.unread_operator_count == 1

        # Reusing idempotency key with different content raises conflict
        with pytest.raises(ConversationConflictError):
            await service.persist_customer_message(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv.id,
                content="Different payload with same key",
                language="en",
                idempotency_key="in-cust-1",
            )

        # Operator reply defaults to sending and resets unread_operator_count to 0
        m3, c3 = await service.persist_operator_message(
            session,
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv.id,
            content="Thank you, we are updating your slot.",
            language="en",
        )
        assert c3 is True
        assert m3.sender_role == "operator"
        assert m3.delivery_state == "sending"

        detail_after_op = await service.get_conversation_by_id(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv.id
        )
        assert detail_after_op.conversation.unread_operator_count == 0
        assert detail_after_op.conversation.status == "awaiting_customer"

        # Chronological ordering verified
        ordered = await service.list_messages(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv.id
        )
        assert [m.id for m in ordered] == [m1.id, m2.id, m3.id]

        # Invalid role, empty/whitespace content, and >2,000-char content rejected
        with pytest.raises(ConversationValidationError):
            await service.persist_message(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv.id,
                sender_role="internal_note",
                content="Invalid",
            )
        with pytest.raises(ConversationValidationError):
            await service.persist_customer_message(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv.id,
                content="   ",
            )
        with pytest.raises(ConversationValidationError):
            await service.persist_customer_message(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv.id,
                content="x" * (MAX_MESSAGE_CONTENT_LENGTH + 1),
            )

        # Resolving blocks subsequent messages
        await service.resolve_conversation(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv.id
        )
        with pytest.raises(InvalidConversationTransitionError):
            await service.persist_customer_message(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv.id,
                content="Too late after resolved",
            )


# ----------------------------------------------------------------------
# 3. Internal Notes Isolation Tests
# ----------------------------------------------------------------------


async def test_internal_notes_strict_isolation_and_metadata_preservation(
    db_session_factory,
) -> None:
    """Verify notes never appear in messages or customer view and never touch message metadata."""
    service = ConversationService()
    _, ndr_a = await _seed_ndr(
        db_session_factory,
        tms_key_hash=TENANT_A_HASH,
        awb="DLV_NOTE_1",
        ndr_id="NDR_NOTE_1",
    )

    async with db_session_factory() as session:
        conv, _ = await service.create_conversation_from_ndr(
            session, tms_key_hash=TENANT_A_HASH, ndr_case_id=ndr_a
        )
        msg, _ = await service.persist_customer_message(
            session,
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv.id,
            content="Please deliver after 4 PM",
            language="en",
        )
        before_note = await service.get_conversation_by_id(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv.id
        )

        note = await service.add_internal_note(
            session,
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv.id,
            note="Customer asked for evening callback; verify courier hub capacity.",
            author_label="Ops Supervisor",
        )
        assert note.author_label == "Ops Supervisor"

        after_note = await service.get_conversation_by_id(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv.id
        )
        # Notes never alter last_message_at, last_message_preview, or unread_operator_count
        assert after_note.conversation.last_message_at == before_note.conversation.last_message_at
        assert after_note.conversation.last_message_preview == before_note.conversation.last_message_preview
        assert after_note.conversation.unread_operator_count == before_note.conversation.unread_operator_count

        # Message retrieval and customer-facing view exclude all notes
        messages_only = await service.list_messages(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv.id
        )
        assert [m.id for m in messages_only] == [msg.id]

        customer_view = await service.get_customer_conversation_view(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv.id
        )
        assert isinstance(customer_view, CustomerConversationView)
        assert len(customer_view.messages) == 1
        assert not hasattr(customer_view, "notes")
        assert "courier hub capacity" not in customer_view.model_dump_json()

        # Cross-tenant note access rejected
        with pytest.raises(ConversationNotFoundError):
            await service.list_internal_notes(
                session, tms_key_hash=TENANT_B_HASH, conversation_id=conv.id
            )
        with pytest.raises(ConversationNotFoundError):
            await service.add_internal_note(
                session,
                tms_key_hash=TENANT_B_HASH,
                conversation_id=conv.id,
                note="Cross-tenant note attempt",
            )

        # Empty and oversized notes rejected
        with pytest.raises(ConversationValidationError):
            await service.add_internal_note(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv.id,
                note="",
            )
        with pytest.raises(ConversationValidationError):
            await service.add_internal_note(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv.id,
                note="n" * (MAX_NOTE_LENGTH + 1),
            )

        # Resolved conversation rejects new notes too
        await service.resolve_conversation(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv.id
        )
        with pytest.raises(InvalidConversationTransitionError):
            await service.add_internal_note(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv.id,
                note="Post-resolution note",
            )


# ----------------------------------------------------------------------
# 4. Lifecycle Transition & Takeover Tests
# ----------------------------------------------------------------------


async def test_lifecycle_transitions_takeover_release_and_resolved_immutability(
    db_session_factory,
) -> None:
    """Verify state machine guards, takeover blocking assistant replies, release, and resolve."""
    fixed_time = datetime(2026, 12, 25, 10, 0, tzinfo=timezone.utc)
    service = ConversationService(now_fn=lambda: fixed_time)
    _, ndr_a = await _seed_ndr(
        db_session_factory,
        tms_key_hash=TENANT_A_HASH,
        awb="DLV_LIFE_1",
        ndr_id="NDR_LIFE_1",
    )

    async with db_session_factory() as session:
        conv, _ = await service.create_conversation_from_ndr(
            session, tms_key_hash=TENANT_A_HASH, ndr_case_id=ndr_a
        )

        # Valid transitions: active -> awaiting_operator -> awaiting_customer
        s1 = await service.update_conversation_status(
            session,
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv.id,
            target_status="awaiting_operator",
        )
        assert s1.status == "awaiting_operator"

        # Invalid same-status or unsupported transition rejected
        with pytest.raises(InvalidConversationTransitionError):
            await service.update_conversation_status(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv.id,
                target_status="awaiting_operator",
            )
        with pytest.raises(ConversationValidationError):
            await service.update_conversation_status(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv.id,
                target_status="reopened_invalid",
            )

        # Release before takeover is invalid
        with pytest.raises(InvalidConversationTransitionError):
            await service.release_human_takeover(
                session, tms_key_hash=TENANT_A_HASH, conversation_id=conv.id
            )

        # Take over conversation -> keeps status separate, sets taken_over_at, blocks assistant
        taken = await service.take_over_conversation(
            session,
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv.id,
            assigned_operator="Anita Ops",
        )
        assert taken.human_takeover is True
        assert taken.assigned_operator == "Anita Ops"
        assert taken.taken_over_at == fixed_time
        assert taken.status == "awaiting_operator"

        # Duplicate takeover rejected
        with pytest.raises(InvalidConversationTransitionError):
            await service.take_over_conversation(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv.id,
                assigned_operator="Another Ops",
            )

        # Assistant workflow blocked while human_takeover=True; operator message allowed
        with pytest.raises(InvalidConversationTransitionError):
            await service.persist_assistant_message(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv.id,
                content="Automated message should be blocked",
            )
        op_msg, _ = await service.persist_operator_message(
            session,
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv.id,
            content="Human operator stepping in.",
        )
        assert op_msg.sender_role == "operator"

        # Release takeover -> clears assigned_operator and taken_over_at, re-enables assistant
        released = await service.release_human_takeover(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv.id
        )
        assert released.human_takeover is False
        assert released.assigned_operator is None
        assert released.taken_over_at is None

        asst_after_release, _ = await service.persist_assistant_message(
            session,
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv.id,
            content="Automated follow-up resumed.",
        )
        assert asst_after_release.sender_role == "assistant"

        # Resolving sets resolved_at and prevents reopening or re-resolving
        resolved = await service.resolve_conversation(
            session, tms_key_hash=TENANT_A_HASH, conversation_id=conv.id
        )
        assert resolved.status == "resolved"
        assert resolved.resolved_at == fixed_time

        with pytest.raises(InvalidConversationTransitionError):
            await service.update_conversation_status(
                session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv.id,
                target_status="active",
            )
        with pytest.raises(InvalidConversationTransitionError):
            await service.take_over_conversation(
                session, tms_key_hash=TENANT_A_HASH, conversation_id=conv.id
            )


# ----------------------------------------------------------------------
# 5. Concurrency & Race Condition Tests
# ----------------------------------------------------------------------


async def test_concurrent_conversation_creation_produces_single_row(
    db_session_factory,
) -> None:
    """Two concurrent creation calls for the same NDR case converge to one Conversation row."""
    service = ConversationService()
    _, ndr_a = await _seed_ndr(
        db_session_factory,
        tms_key_hash=TENANT_A_HASH,
        awb="DLV_RACE_C",
        ndr_id="NDR_RACE_C",
    )

    async def worker():
        async with db_session_factory() as s:
            return await service.create_conversation_from_ndr(
                s, tms_key_hash=TENANT_A_HASH, ndr_case_id=ndr_a
            )

    results = await asyncio.gather(worker(), worker(), worker())
    ids = {conv.id for conv, _ in results}
    created_flags = [created for _, created in results]

    assert len(ids) == 1
    assert created_flags.count(True) == 1
    assert created_flags.count(False) == 2

    async with db_session_factory() as verify_session:
        total_rows = (
            await verify_session.execute(
                text(
                    "SELECT COUNT(*) FROM conversations WHERE tms_key_hash = :tk AND ndr_case_id = :nid"
                ),
                {"tk": TENANT_A_HASH, "nid": ndr_a},
            )
        ).scalar_one()
        assert total_rows == 1


async def test_concurrent_idempotent_messages_increment_unread_once(
    db_session_factory,
) -> None:
    """Concurrent identical idempotent customer messages create 1 row and increment unread once."""
    service = ConversationService()
    _, ndr_a = await _seed_ndr(
        db_session_factory,
        tms_key_hash=TENANT_A_HASH,
        awb="DLV_RACE_M",
        ndr_id="NDR_RACE_M",
    )
    async with db_session_factory() as session:
        conv, _ = await service.create_conversation_from_ndr(
            session, tms_key_hash=TENANT_A_HASH, ndr_case_id=ndr_a
        )
        conv_id = conv.id

    async def send_duplicate():
        async with db_session_factory() as s:
            return await service.persist_customer_message(
                s,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                content="Deliver on Saturday morning",
                language="en",
                idempotency_key="wa-msg-race-99",
            )

    res1, res2 = await asyncio.gather(send_duplicate(), send_duplicate())
    assert res1[0].id == res2[0].id
    assert sorted([res1[1], res2[1]]) == [False, True]

    async with db_session_factory() as verify_session:
        detail = await service.get_conversation_by_id(
            verify_session, tms_key_hash=TENANT_A_HASH, conversation_id=conv_id
        )
        assert len(detail.messages) == 1
        assert detail.conversation.unread_operator_count == 1


async def test_concurrent_message_insertion_racing_with_resolution(
    db_session_factory,
) -> None:
    """Message insertion and resolution serialize cleanly under FOR UPDATE without post-resolve leaks."""
    service = ConversationService()
    _, ndr_a = await _seed_ndr(
        db_session_factory,
        tms_key_hash=TENANT_A_HASH,
        awb="DLV_RACE_R",
        ndr_id="NDR_RACE_R",
    )
    async with db_session_factory() as session:
        conv, _ = await service.create_conversation_from_ndr(
            session, tms_key_hash=TENANT_A_HASH, ndr_case_id=ndr_a
        )
        conv_id = conv.id

    async def append_msg():
        async with db_session_factory() as s:
            try:
                msg, _ = await service.persist_customer_message(
                    s,
                    tms_key_hash=TENANT_A_HASH,
                    conversation_id=conv_id,
                    content="Concurrent customer message",
                    language="en",
                )
                return ("msg_ok", msg.id)
            except InvalidConversationTransitionError:
                return ("msg_rejected_resolved", None)

    async def do_resolve():
        async with db_session_factory() as s:
            resolved = await service.resolve_conversation(
                s, tms_key_hash=TENANT_A_HASH, conversation_id=conv_id
            )
            return ("resolved", resolved.status)

    msg_outcome, res_outcome = await asyncio.gather(append_msg(), do_resolve())
    assert res_outcome == ("resolved", "resolved")

    async with db_session_factory() as verify_session:
        detail = await service.get_conversation_by_id(
            verify_session, tms_key_hash=TENANT_A_HASH, conversation_id=conv_id
        )
        assert detail.conversation.status == "resolved"
        assert detail.conversation.resolved_at is not None
        if msg_outcome[0] == "msg_rejected_resolved":
            assert len(detail.messages) == 0
        else:
            assert len(detail.messages) == 1

        with pytest.raises(InvalidConversationTransitionError):
            await service.persist_customer_message(
                verify_session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                content="Should always reject after resolve",
            )


async def test_concurrent_takeover_racing_with_assistant_message(
    db_session_factory,
) -> None:
    """Takeover and assistant message serialize strictly under FOR UPDATE."""
    service = ConversationService()
    _, ndr_a = await _seed_ndr(
        db_session_factory,
        tms_key_hash=TENANT_A_HASH,
        awb="DLV_RACE_T",
        ndr_id="NDR_RACE_T",
    )
    async with db_session_factory() as session:
        conv, _ = await service.create_conversation_from_ndr(
            session, tms_key_hash=TENANT_A_HASH, ndr_case_id=ndr_a
        )
        conv_id = conv.id

    async def take_over():
        async with db_session_factory() as s:
            updated = await service.take_over_conversation(
                s,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                assigned_operator="Ravi Ops",
            )
            return updated.taken_over_at

    async def assistant_reply():
        async with db_session_factory() as s:
            try:
                msg, _ = await service.persist_assistant_message(
                    s,
                    tms_key_hash=TENANT_A_HASH,
                    conversation_id=conv_id,
                    content="Concurrent AI reply",
                )
                return ("asst_ok", msg.created_at)
            except InvalidConversationTransitionError:
                return ("asst_blocked", None)

    taken_at, asst_outcome = await asyncio.gather(take_over(), assistant_reply())
    assert taken_at is not None

    async with db_session_factory() as verify_session:
        detail = await service.get_conversation_by_id(
            verify_session, tms_key_hash=TENANT_A_HASH, conversation_id=conv_id
        )
        assert detail.conversation.human_takeover is True
        if asst_outcome[0] == "asst_blocked":
            assert len(detail.messages) == 0
        else:
            assert len(detail.messages) == 1

        # Subsequent assistant attempt MUST always be blocked now that takeover committed
        with pytest.raises(InvalidConversationTransitionError):
            await service.persist_assistant_message(
                verify_session,
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                content="Should always block post-takeover",
            )


def test_build_safe_message_preview_masks_phones_and_sensitive_urls() -> None:
    preview = build_safe_message_preview(
        "My phone is 9876543210  \n and link https://pay.example/a?sig=123 pincode 560038"
    )
    assert "9876543210" not in preview
    assert "98XXXXXX10" in preview
    assert "560038" in preview
    assert "sig=123" not in preview
    assert "[REDACTED_QUERY]" in preview
