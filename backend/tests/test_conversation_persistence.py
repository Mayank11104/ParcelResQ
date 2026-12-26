"""Database, constraint, migration, and tenant-isolation tests for Stage 4B.1.

Runs exclusively against the isolated PostgreSQL test database (`parcelresq_test`)
and never touches live TMS endpoints or the development database.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.core.database import Base, create_engine_and_sessionmaker
import app.features.conversations.models  # noqa: F401
import app.features.ndr.models  # noqa: F401
import app.features.recovery.models  # noqa: F401
from app.features.conversations.exceptions import InvalidConversationTransitionError
from app.features.conversations.models import (
    MAX_MESSAGE_CONTENT_LENGTH,
    MAX_NOTE_LENGTH,
    MAX_STORED_MESSAGE_CONTENT_LENGTH,
    MESSAGE_DELIVERY_STATES,
    Conversation,
    ConversationMessage,
    ConversationNote,
)
from app.features.conversations.state_machine import (
    MessageDeliveryState,
    WorkflowStage,
    assert_valid_delivery_state_transition,
    assert_valid_workflow_stage_transition,
)
from app.features.ndr.models import NdrCase, Shipment
from app.features.recovery.models import TmsOperation
from app.shared.security import hash_api_key

BACKEND_DIR = Path(__file__).resolve().parents[1]
TENANT_A_HASH = hash_api_key("tms_stage4b1_tenant_a_0001")
TENANT_B_HASH = hash_api_key("tms_stage4b1_tenant_b_0002")
EXPECTED_HEAD_REVISION = "f2a9c4b7d1e3"
PHASE5_REVISION = "c8d1f4e2a9b7"
STAGE4B1_REVISION = "112a6e7052ab"
EXPECTED_PARENT_REVISION = "6ec6fb055bb9"


def _build_test_db_url() -> str:
    base_url = Settings().require_database_url()
    test_url = make_url(base_url).set(database="parcelresq_test")
    assert test_url.database == "parcelresq_test"
    return test_url.render_as_string(hide_password=False)


def _get_test_alembic_config(test_url: str) -> AlembicConfig:
    assert make_url(test_url).database == "parcelresq_test"
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", test_url)
    return cfg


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
def conv_migrated_db_url() -> str:
    test_url = _build_test_db_url()
    asyncio.run(_ensure_test_database(test_url))
    cfg = _get_test_alembic_config(test_url)
    alembic_command.upgrade(cfg, "head")
    return test_url


@pytest.fixture()
async def db_session_factory(conv_migrated_db_url: str):
    engine, session_factory = create_engine_and_sessionmaker(conv_migrated_db_url)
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
        # Leave parcelresq_test clean so subsequent modules' downgrade tests run cleanly
        async with session_factory() as session:
            await session.execute(truncate_sql)
            await session.commit()
        await engine.dispose()


async def _seed_shipment_and_ndr(
    session,
    *,
    tms_key_hash: str,
    awb: str,
    ndr_id: str,
) -> tuple[UUID, UUID]:
    shipment = Shipment(
        tms_key_hash=tms_key_hash,
        awb=awb,
        brand="TestBrand",
        delivery_status="NDR",
        payment_mode="COD",
        cod_amount=999,
        customer_display_name="T*** U***",
        customer_phone_hash=hash_api_key(f"phone_{awb}_{tms_key_hash[:8]}"),
        customer_phone_masked="+91 ******0001",
        address_city="Bengaluru",
        address_pincode="560038",
        items_summary=[{"sku": "SKU-1", "qty": 1}],
    )
    session.add(shipment)
    await session.flush()

    ndr = NdrCase(
        shipment_id=shipment.id,
        tms_key_hash=tms_key_hash,
        ndr_id=ndr_id,
        awb=awb,
        reason_code="CUSTOMER_NOT_REACHABLE",
        courier_remark="Not reachable",
        attempt_no=1,
        attempted_at=datetime.now(timezone.utc),
        preferred_language="en",
        ndr_status="open",
        ingestion_source="polling",
    )
    session.add(ndr)
    await session.flush()
    return shipment.id, ndr.id


def test_metadata_registers_conversation_models_and_alembic_head() -> None:
    """Verify Base.metadata registers all three conversation tables and single head."""
    for table_name in ("conversations", "conversation_messages", "conversation_notes"):
        assert table_name in Base.metadata.tables

    conv_table = Base.metadata.tables["conversations"]
    fk_names = {fk.name for fk in conv_table.foreign_keys}
    assert "fk_conversations_tenant_shipment" in fk_names
    assert "fk_conversations_tenant_ndr_case" in fk_names
    assert "fk_conversations_tenant_active_tms_op" in fk_names

    msg_table = Base.metadata.tables["conversation_messages"]
    assert {fk.name for fk in msg_table.foreign_keys} == {
        "fk_conv_messages_tenant_conversation"
    }

    note_table = Base.metadata.tables["conversation_notes"]
    assert {fk.name for fk in note_table.foreign_keys} == {
        "fk_conv_notes_tenant_conversation"
    }

    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    assert script.get_heads() == [EXPECTED_HEAD_REVISION]
    head_rev = script.get_revision(EXPECTED_HEAD_REVISION)
    assert head_rev is not None
    assert head_rev.down_revision == PHASE5_REVISION
    phase5_rev = script.get_revision(PHASE5_REVISION)
    assert phase5_rev is not None
    assert phase5_rev.down_revision == "29bc7a35d542"
    phase1_rev = script.get_revision("29bc7a35d542")
    assert phase1_rev is not None
    assert phase1_rev.down_revision == STAGE4B1_REVISION
    stage4b1_rev = script.get_revision(STAGE4B1_REVISION)
    assert stage4b1_rev is not None
    assert stage4b1_rev.down_revision == EXPECTED_PARENT_REVISION


async def test_migration_downgrade_reupgrade_and_alembic_check_on_test_db(
    conv_migrated_db_url: str,
    db_session_factory,
) -> None:
    """Verify clean downgrade to 6ec6fb055bb9, data preservation on NDR tables, re-upgrade, and alembic check."""
    cfg = _get_test_alembic_config(conv_migrated_db_url)

    # Seed existing shipment/NDR row before downgrade to verify existing tables remain untouched
    async with db_session_factory() as session:
        await _seed_shipment_and_ndr(
            session,
            tms_key_hash=TENANT_A_HASH,
            awb="DLV_MIG_KEEP",
            ndr_id="NDR_MIG_KEEP",
        )
        await session.commit()

    try:
        # Downgrade ONLY 112a6e7052ab -> 6ec6fb055bb9 on parcelresq_test
        await asyncio.to_thread(alembic_command.downgrade, cfg, EXPECTED_PARENT_REVISION)

        async with db_session_factory() as session:
            tables = set(
                (
                    await session.execute(
                        text(
                            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert "conversations" not in tables
            assert "conversation_messages" not in tables
            assert "conversation_notes" not in tables
            assert "shipments" in tables
            assert "ndr_cases" in tables
            assert "tms_operations" in tables
            assert "customer_opt_outs" in tables

            kept_ndr = (
                await session.execute(
                    text("SELECT COUNT(*) FROM ndr_cases WHERE ndr_id = 'NDR_MIG_KEEP'")
                )
            ).scalar_one()
            assert kept_ndr == 1

            version_num = (
                await session.execute(text("SELECT version_num FROM alembic_version"))
            ).scalar_one()
            assert version_num == EXPECTED_PARENT_REVISION

        # Re-upgrade to head and confirm zero drift with `alembic check`
        await asyncio.to_thread(alembic_command.upgrade, cfg, "head")
        await asyncio.to_thread(alembic_command.check, cfg)

        async with db_session_factory() as session:
            version_after = (
                await session.execute(text("SELECT version_num FROM alembic_version"))
            ).scalar_one()
            assert version_after == EXPECTED_HEAD_REVISION

            tables_after = set(
                (
                    await session.execute(
                        text(
                            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert {
                "conversations",
                "conversation_messages",
                "conversation_notes",
            }.issubset(tables_after)
    finally:
        await asyncio.to_thread(alembic_command.upgrade, cfg, "head")


async def test_composite_tenant_isolation_blocks_cross_tenant_references(
    db_session_factory,
) -> None:
    """Verify PostgreSQL composite FKs reject every cross-tenant parent reference."""
    async with db_session_factory() as session:
        ship_a, ndr_a = await _seed_shipment_and_ndr(
            session, tms_key_hash=TENANT_A_HASH, awb="DLV_A1", ndr_id="NDR_A1"
        )
        ship_b, ndr_b = await _seed_shipment_and_ndr(
            session, tms_key_hash=TENANT_B_HASH, awb="DLV_B1", ndr_id="NDR_B1"
        )

        # Valid same-tenant conversation for Tenant A
        conv_a = Conversation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ship_a,
            ndr_case_id=ndr_a,
            awb="DLV_A1",
            status="active",
            preferred_language="en",
        )
        session.add(conv_a)
        await session.commit()
        conv_a_id = conv_a.id

        # 4. Tenant A cannot reference Tenant B's shipment
        with pytest.raises(IntegrityError):
            session.add(
                Conversation(
                    tms_key_hash=TENANT_A_HASH,
                    shipment_id=ship_b,
                    ndr_case_id=None,
                    awb="DLV_B1",
                )
            )
            await session.flush()
        await session.rollback()

        # 5. Tenant A cannot reference Tenant B's NDR case (even with Tenant A's shipment)
        with pytest.raises(IntegrityError):
            session.add(
                Conversation(
                    tms_key_hash=TENANT_A_HASH,
                    shipment_id=ship_a,
                    ndr_case_id=ndr_b,
                    awb="DLV_A1",
                )
            )
            await session.flush()
        await session.rollback()

        # 6. Tenant B cannot attach a message to Tenant A's conversation
        with pytest.raises(IntegrityError):
            session.add(
                ConversationMessage(
                    tms_key_hash=TENANT_B_HASH,
                    conversation_id=conv_a_id,
                    sender_role="customer",
                    content="Cross-tenant message",
                    delivery_state="received",
                )
            )
            await session.flush()
        await session.rollback()

        # 7. Tenant B cannot attach a note to Tenant A's conversation
        with pytest.raises(IntegrityError):
            session.add(
                ConversationNote(
                    tms_key_hash=TENANT_B_HASH,
                    conversation_id=conv_a_id,
                    note="Cross-tenant note",
                )
            )
            await session.flush()
        await session.rollback()


async def test_duplicate_ndr_case_conversation_and_idempotency_constraints(
    db_session_factory,
) -> None:
    """Verify (tms_key_hash, ndr_case_id) uniqueness and message idempotency partial index."""
    async with db_session_factory() as session:
        ship_a, ndr_a = await _seed_shipment_and_ndr(
            session, tms_key_hash=TENANT_A_HASH, awb="DLV_DUP1", ndr_id="NDR_DUP1"
        )
        conv = Conversation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ship_a,
            ndr_case_id=ndr_a,
            awb="DLV_DUP1",
        )
        session.add(conv)
        await session.commit()
        conv_id = conv.id

        # 8. Duplicate (tms_key_hash, ndr_case_id) rejected
        with pytest.raises(IntegrityError):
            session.add(
                Conversation(
                    tms_key_hash=TENANT_A_HASH,
                    shipment_id=ship_a,
                    ndr_case_id=ndr_a,
                    awb="DLV_DUP1",
                )
            )
            await session.flush()
        await session.rollback()

        # Two messages with NULL idempotency_key allowed; duplicate non-null key rejected
        session.add_all(
            [
                ConversationMessage(
                    tms_key_hash=TENANT_A_HASH,
                    conversation_id=conv_id,
                    sender_role="customer",
                    content="First unkeyed message",
                    delivery_state="received",
                    idempotency_key=None,
                ),
                ConversationMessage(
                    tms_key_hash=TENANT_A_HASH,
                    conversation_id=conv_id,
                    sender_role="customer",
                    content="Second unkeyed message",
                    delivery_state="received",
                    idempotency_key=None,
                ),
                ConversationMessage(
                    tms_key_hash=TENANT_A_HASH,
                    conversation_id=conv_id,
                    sender_role="assistant",
                    content="Keyed reply",
                    delivery_state="sent",
                    idempotency_key="msg-idem-1",
                ),
            ]
        )
        await session.commit()

        with pytest.raises(IntegrityError):
            session.add(
                ConversationMessage(
                    tms_key_hash=TENANT_A_HASH,
                    conversation_id=conv_id,
                    sender_role="assistant",
                    content="Duplicate keyed reply",
                    delivery_state="sent",
                    idempotency_key="msg-idem-1",
                )
            )
            await session.flush()
        await session.rollback()


async def test_check_constraints_reject_invalid_enums_counts_and_lengths(
    db_session_factory,
) -> None:
    """Verify DB check constraints enforce status, language, role, delivery_state, counts, and length bounds."""
    async with db_session_factory() as session:
        ship_a, ndr_a = await _seed_shipment_and_ndr(
            session, tms_key_hash=TENANT_A_HASH, awb="DLV_CHK1", ndr_id="NDR_CHK1"
        )
        conv = Conversation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ship_a,
            ndr_case_id=ndr_a,
            awb="DLV_CHK1",
        )
        session.add(conv)
        await session.commit()
        conv_id = conv.id

        invalid_conversations = [
            Conversation(
                tms_key_hash=TENANT_A_HASH,
                shipment_id=ship_a,
                ndr_case_id=None,
                awb="DLV_CHK1",
                status="bogus_status",
            ),
            Conversation(
                tms_key_hash=TENANT_A_HASH,
                shipment_id=ship_a,
                ndr_case_id=None,
                awb="DLV_CHK1",
                preferred_language="fr",
            ),
            Conversation(
                tms_key_hash=TENANT_A_HASH,
                shipment_id=ship_a,
                ndr_case_id=None,
                awb="DLV_CHK1",
                unread_operator_count=-1,
            ),
        ]
        for bad_conv in invalid_conversations:
            with pytest.raises(IntegrityError):
                session.add(bad_conv)
                await session.flush()
            await session.rollback()

        invalid_messages = [
            ConversationMessage(
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                sender_role="internal_note",
                content="Should not be allowed",
                delivery_state="sent",
            ),
            ConversationMessage(
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                sender_role="assistant",
                content="Invalid state",
                delivery_state="read_fake",
            ),
            ConversationMessage(
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                sender_role="customer",
                content="Bad language",
                language="de",
                delivery_state="received",
            ),
            ConversationMessage(
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                sender_role="customer",
                content="",
                delivery_state="received",
            ),
            ConversationMessage(
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                sender_role="customer",
                content="x" * (MAX_STORED_MESSAGE_CONTENT_LENGTH + 1),
                delivery_state="received",
            ),
        ]
        for bad_msg in invalid_messages:
            with pytest.raises(IntegrityError):
                session.add(bad_msg)
                await session.flush()
            await session.rollback()

        invalid_notes = [
            ConversationNote(
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                note="",
            ),
            ConversationNote(
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                note="n" * (MAX_NOTE_LENGTH + 1),
            ),
        ]
        for bad_note in invalid_notes:
            with pytest.raises(IntegrityError):
                session.add(bad_note)
                await session.flush()
            await session.rollback()

        # Boundary exact 2,000-character message & note succeed cleanly
        session.add(
            ConversationMessage(
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                sender_role="customer",
                content="a" * MAX_MESSAGE_CONTENT_LENGTH,
                language="ta",
                delivery_state="received",
            )
        )
        session.add(
            ConversationNote(
                tms_key_hash=TENANT_A_HASH,
                conversation_id=conv_id,
                note="b" * MAX_NOTE_LENGTH,
                author_label="Ops Lead",
            )
        )
        await session.commit()


async def test_on_delete_behaviors_nullable_tokens_and_ordering(
    db_session_factory,
) -> None:
    """Verify NDR SET NULL, shipment RESTRICT, conversation CASCADE, and token nullability."""
    async with db_session_factory() as session:
        ship_a, ndr_a = await _seed_shipment_and_ndr(
            session, tms_key_hash=TENANT_A_HASH, awb="DLV_DEL1", ndr_id="NDR_DEL1"
        )

        # 13. Multiple conversations with NULL customer tokens and nullable ndr_case_id succeed
        conv_with_ndr = Conversation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ship_a,
            ndr_case_id=ndr_a,
            awb="DLV_DEL1",
            customer_token_hash=None,
            customer_token_expires_at=None,
        )
        token_hash = hash_api_key("cust_tok_001")
        conv_without_ndr = Conversation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ship_a,
            ndr_case_id=None,
            awb="DLV_DEL1",
            customer_token_hash=token_hash,
            customer_token_expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
        )
        session.add_all([conv_with_ndr, conv_without_ndr])
        await session.commit()
        conv_with_ndr_id = conv_with_ndr.id
        conv_without_ndr_id = conv_without_ndr.id

        # Duplicate non-null customer_token_hash rejected cleanly by partial unique index
        with pytest.raises(IntegrityError):
            session.add(
                Conversation(
                    tms_key_hash=TENANT_A_HASH,
                    shipment_id=ship_a,
                    ndr_case_id=None,
                    awb="DLV_DEL1",
                    customer_token_hash=token_hash,
                )
            )
            await session.flush()
        await session.rollback()

        t0 = datetime(2026, 12, 25, 6, 0, tzinfo=timezone.utc)
        msg_1 = ConversationMessage(
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv_with_ndr_id,
            sender_role="assistant",
            content="Msg 1",
            language="hinglish",
            delivery_state="sent",
            created_at=t0,
        )
        msg_2 = ConversationMessage(
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv_with_ndr_id,
            sender_role="customer",
            content="Msg 2",
            language="hinglish",
            delivery_state="received",
            created_at=t0 + timedelta(seconds=5),
        )
        note_1 = ConversationNote(
            tms_key_hash=TENANT_A_HASH,
            conversation_id=conv_with_ndr_id,
            note="Internal escalation note",
            author_label="Shift Lead",
        )
        session.add_all([msg_1, msg_2, note_1])
        await session.commit()

        # Chronological ordering query matches index cleanly
        ordered_msgs = (
            await session.execute(
                select(ConversationMessage)
                .where(
                    ConversationMessage.tms_key_hash == TENANT_A_HASH,
                    ConversationMessage.conversation_id == conv_with_ndr_id,
                )
                .order_by(ConversationMessage.created_at.asc(), ConversationMessage.id.asc())
            )
        ).scalars().all()
        assert [m.content for m in ordered_msgs] == ["Msg 1", "Msg 2"]

        # 10. Deleting NDR case sets ndr_case_id = NULL without deleting conversation or messages
        await session.execute(
            text("DELETE FROM ndr_cases WHERE id = :nid"), {"nid": ndr_a}
        )
        await session.commit()

        refreshed = await session.get(Conversation, conv_with_ndr_id)
        assert refreshed is not None
        assert refreshed.tms_key_hash == TENANT_A_HASH
        assert refreshed.ndr_case_id is None

        msg_count_after_ndr_del = (
            await session.execute(
                text("SELECT COUNT(*) FROM conversation_messages WHERE conversation_id = :cid"),
                {"cid": conv_with_ndr_id},
            )
        ).scalar_one()
        assert msg_count_after_ndr_del == 2

        # 11. Deleting a shipment referenced by a conversation is rejected (ON DELETE RESTRICT)
        with pytest.raises(IntegrityError):
            await session.execute(
                text("DELETE FROM shipments WHERE id = :sid"), {"sid": ship_a}
            )
            await session.flush()
        await session.rollback()

        # 12. Deleting a conversation cascades its messages and notes cleanly
        await session.execute(
            text("DELETE FROM conversations WHERE id = :cid"), {"cid": conv_with_ndr_id}
        )
        await session.commit()

        rem_msgs = (
            await session.execute(
                text("SELECT COUNT(*) FROM conversation_messages WHERE conversation_id = :cid"),
                {"cid": conv_with_ndr_id},
            )
        ).scalar_one()
        rem_notes = (
            await session.execute(
                text("SELECT COUNT(*) FROM conversation_notes WHERE conversation_id = :cid"),
                {"cid": conv_with_ndr_id},
            )
        ).scalar_one()
        assert rem_msgs == 0
        assert rem_notes == 0

        # Deleting the last conversation removes RESTRICT blocker, so shipment delete succeeds
        await session.execute(
            text("DELETE FROM conversations WHERE id = :cid"), {"cid": conv_without_ndr_id}
        )
        await session.commit()
        await session.execute(
            text("DELETE FROM shipments WHERE id = :sid"), {"sid": ship_a}
        )
        await session.commit()


# ----------------------------------------------------------------------
# Stage 5.2B Phase 1: Orchestration Schema, Constraints & Delivery States
# ----------------------------------------------------------------------


async def test_phase1_upgrade_preserves_existing_rows_downgrade_guards_and_check(
    conv_migrated_db_url: str,
    db_session_factory,
) -> None:
    """Upgrade from 112a6e7052ab preserves existing conversations and legacy message states."""
    cfg = _get_test_alembic_config(conv_migrated_db_url)
    expected_new_conv_cols = {
        "processing_lease_id",
        "lease_generation",
        "processing_lease_expires_at",
        "state_version",
        "workflow_stage",
        "pending_action_version",
        "pending_action_type",
        "pending_action_fingerprint",
        "pending_action_payload",
        "pending_address_draft_ciphertext",
        "pending_action_expires_at",
        "clarification_count",
        "handoff_reason",
        "reminder_count",
        "reminder_due_at",
        "next_reminder_at",
        "reminder_sent_at",
        "active_tms_operation_id",
    }

    try:
        # Downgrade to Stage 4B.1 revision and seed legacy rows
        await asyncio.to_thread(alembic_command.downgrade, cfg, STAGE4B1_REVISION)

        async with db_session_factory() as session:
            ship_id, ndr_id = await _seed_shipment_and_ndr(
                session,
                tms_key_hash=TENANT_A_HASH,
                awb="DLV_PH1_UPG",
                ndr_id="NDR_PH1_UPG",
            )
            conv_id = uuid4()
            await session.execute(
                text(
                    "INSERT INTO conversations "
                    "(id, tms_key_hash, ndr_case_id, shipment_id, awb) "
                    "VALUES (:id, :tk, :ndr, :ship, :awb)"
                ),
                {
                    "id": conv_id,
                    "tk": TENANT_A_HASH,
                    "ndr": ndr_id,
                    "ship": ship_id,
                    "awb": "DLV_PH1_UPG",
                },
            )
            for ds in ("received", "sending", "sent", "failed"):
                await session.execute(
                    text(
                        "INSERT INTO conversation_messages "
                        "(id, tms_key_hash, conversation_id, sender_role, content, delivery_state) "
                        "VALUES (:id, :tk, :cid, 'assistant', :content, :ds)"
                    ),
                    {
                        "id": uuid4(),
                        "tk": TENANT_A_HASH,
                        "cid": conv_id,
                        "content": f"legacy {ds}",
                        "ds": ds,
                    },
                )
            await session.commit()

        # Upgrade 112a6e7052ab -> 29bc7a35d542 and verify zero drift
        await asyncio.to_thread(alembic_command.upgrade, cfg, "head")
        await asyncio.to_thread(alembic_command.check, cfg)

        async with db_session_factory() as session:
            rev = (
                await session.execute(text("SELECT version_num FROM alembic_version"))
            ).scalar_one()
            assert rev == EXPECTED_HEAD_REVISION

            conv_cols = set(
                (
                    await session.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_schema = 'public' AND table_name = 'conversations'"
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert expected_new_conv_cols.issubset(conv_cols)

            tms_op_cols = set(
                (
                    await session.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_schema = 'public' AND table_name = 'tms_operations'"
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert "next_retry_at" in tms_op_cols
            assert "dispatched_at" not in tms_op_cols

            indexes = set(
                (
                    await session.execute(
                        text(
                            "SELECT indexname FROM pg_indexes WHERE schemaname = 'public' "
                            "AND tablename IN ('conversations', 'tms_operations')"
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert {
                "ix_conversations_lease_expiry",
                "ix_conversations_reminder_due",
                "ix_conversations_tenant_active_op",
                "ix_tms_operations_pending_dispatch",
            }.issubset(indexes)

            # Pre-existing conversation survived with safe defaults
            survived = await session.get(Conversation, conv_id)
            assert survived is not None
            assert survived.lease_generation == 0
            assert survived.state_version == 0
            assert survived.workflow_stage == "initial"
            assert survived.pending_action_version == 0
            assert survived.pending_action_type is None
            assert survived.pending_action_fingerprint is None
            assert survived.pending_action_payload is None
            assert survived.pending_address_draft_ciphertext is None
            assert survived.pending_action_expires_at is None
            assert survived.clarification_count == 0
            assert survived.handoff_reason is None
            assert survived.reminder_count == 0
            assert survived.reminder_due_at is None
            assert survived.next_reminder_at is None
            assert survived.reminder_sent_at is None
            assert survived.processing_lease_id is None
            assert survived.processing_lease_expires_at is None
            assert survived.active_tms_operation_id is None

            # Legacy delivery_state rows survived intact
            states = set(
                (
                    await session.execute(
                        text(
                            "SELECT delivery_state FROM conversation_messages "
                            "WHERE conversation_id = :cid"
                        ),
                        {"cid": conv_id},
                    )
                )
                .scalars()
                .all()
            )
            assert states == {"received", "sending", "sent", "failed"}

            # Insert a new-state message and verify downgrade refuses safely instead of silently losing data
            persisted_msg_id = uuid4()
            session.add(
                ConversationMessage(
                    id=persisted_msg_id,
                    tms_key_hash=TENANT_A_HASH,
                    conversation_id=conv_id,
                    sender_role="assistant",
                    content="new persisted state",
                    delivery_state="persisted",
                )
            )
            await session.commit()

        with pytest.raises(RuntimeError, match="incompatible"):
            await asyncio.to_thread(alembic_command.downgrade, cfg, STAGE4B1_REVISION)

        # Remove the new-state row; clean downgrade to 112a6e7052ab and re-upgrade must succeed
        async with db_session_factory() as session:
            await session.execute(
                text("DELETE FROM conversation_messages WHERE id = :id"),
                {"id": persisted_msg_id},
            )
            await session.commit()

        await asyncio.to_thread(alembic_command.downgrade, cfg, STAGE4B1_REVISION)
        async with db_session_factory() as session:
            assert (
                await session.execute(text("SELECT version_num FROM alembic_version"))
            ).scalar_one() == STAGE4B1_REVISION
        await asyncio.to_thread(alembic_command.upgrade, cfg, "head")
        await asyncio.to_thread(alembic_command.check, cfg)
    finally:
        await asyncio.to_thread(alembic_command.upgrade, cfg, "head")


async def test_phase1_workflow_fields_constraints_and_active_tms_op_fk(
    db_session_factory,
) -> None:
    """Verify new Conversation fields, CHECK bounds, and tenant-isolated active_tms_operation_id FK."""
    now = datetime.now(timezone.utc)
    lease_id = uuid4()

    async with db_session_factory() as session:
        ship_a, ndr_a = await _seed_shipment_and_ndr(
            session, tms_key_hash=TENANT_A_HASH, awb="DLV_WF_A", ndr_id="NDR_WF_A"
        )
        ship_b, _ = await _seed_shipment_and_ndr(
            session, tms_key_hash=TENANT_B_HASH, awb="DLV_WF_B", ndr_id="NDR_WF_B"
        )

        op_a = TmsOperation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ship_a,
            awb="DLV_WF_A",
            ndr_case_id=ndr_a,
            operation_type="reattempt",
            status="PENDING",
            idempotency_key="prq-wf-a-001",
            request_fingerprint="a" * 64,
            request_payload={"date": "2026-12-27"},
            next_retry_at=now + timedelta(minutes=5),
        )
        op_b = TmsOperation(
            tms_key_hash=TENANT_B_HASH,
            shipment_id=ship_b,
            awb="DLV_WF_B",
            operation_type="reattempt",
            status="PENDING",
            idempotency_key="prq-wf-b-001",
            request_fingerprint="b" * 64,
            request_payload={"date": "2026-12-27"},
        )
        session.add_all([op_a, op_b])
        await session.flush()
        op_a_id = op_a.id
        op_b_id = op_b.id

        # Valid persistence of every Phase 1 field
        conv = Conversation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ship_a,
            ndr_case_id=ndr_a,
            awb="DLV_WF_A",
            processing_lease_id=lease_id,
            lease_generation=3,
            processing_lease_expires_at=now + timedelta(seconds=45),
            state_version=7,
            workflow_stage="awaiting_confirmation",
            pending_action_version=2,
            pending_action_type="address",
            pending_action_fingerprint="f" * 64,
            pending_action_payload={"slot": "afternoon", "validated": True},
            pending_address_draft_ciphertext="v1:ciphertext_blob_only",
            pending_action_expires_at=now + timedelta(minutes=30),
            clarification_count=1,
            handoff_reason="none",
            reminder_count=1,
            reminder_due_at=now + timedelta(hours=2),
            next_reminder_at=now + timedelta(hours=2),
            reminder_sent_at=now,
            active_tms_operation_id=op_a_id,
        )
        session.add(conv)
        await session.commit()
        conv_id = conv.id

        loaded = await session.get(Conversation, conv_id)
        assert loaded is not None
        assert loaded.processing_lease_id == lease_id
        assert loaded.lease_generation == 3
        assert loaded.state_version == 7
        assert loaded.workflow_stage == "awaiting_confirmation"
        assert loaded.pending_action_version == 2
        assert loaded.pending_action_type == "address"
        assert loaded.pending_action_payload == {"slot": "afternoon", "validated": True}
        assert loaded.pending_address_draft_ciphertext == "v1:ciphertext_blob_only"
        assert loaded.clarification_count == 1
        assert loaded.reminder_count == 1
        assert loaded.active_tms_operation_id == op_a_id

        loaded_op_a = await session.get(TmsOperation, op_a_id)
        assert loaded_op_a is not None
        assert loaded_op_a.next_retry_at is not None

        # Cross-tenant active_tms_operation_id rejected by composite FK
        with pytest.raises(IntegrityError):
            session.add(
                Conversation(
                    tms_key_hash=TENANT_A_HASH,
                    shipment_id=ship_a,
                    ndr_case_id=None,
                    awb="DLV_WF_A",
                    active_tms_operation_id=op_b_id,
                )
            )
            await session.flush()
        await session.rollback()

        # Invalid CHECK values rejected
        invalid_kwargs_list = [
            {"lease_generation": -1},
            {"state_version": -1},
            {"workflow_stage": "not_a_stage"},
            {"pending_action_version": -1},
            {"pending_action_type": "opt_out"},
            {"pending_action_type": "unknown"},
            {"clarification_count": -1},
            {"reminder_count": -1},
            {"reminder_count": 2},
        ]
        for bad_kwargs in invalid_kwargs_list:
            with pytest.raises(IntegrityError):
                session.add(
                    Conversation(
                        tms_key_hash=TENANT_A_HASH,
                        shipment_id=ship_a,
                        ndr_case_id=None,
                        awb="DLV_WF_A",
                        **bad_kwargs,
                    )
                )
                await session.flush()
            await session.rollback()

        # Deleting referenced TmsOperation sets ONLY active_tms_operation_id = NULL
        await session.execute(
            text("DELETE FROM tms_operations WHERE id = :oid"), {"oid": op_a_id}
        )
        await session.commit()
        session.expire_all()

        after_op_del = await session.get(Conversation, conv_id)
        assert after_op_del is not None
        assert after_op_del.tms_key_hash == TENANT_A_HASH
        assert after_op_del.active_tms_operation_id is None


async def test_phase1_message_delivery_states_backward_compatible_and_validated(
    db_session_factory,
) -> None:
    """All 8 delivery states (legacy + new) persist; unknown values are rejected."""
    async with db_session_factory() as session:
        ship_a, ndr_a = await _seed_shipment_and_ndr(
            session, tms_key_hash=TENANT_A_HASH, awb="DLV_DS_A", ndr_id="NDR_DS_A"
        )
        conv = Conversation(
            tms_key_hash=TENANT_A_HASH,
            shipment_id=ship_a,
            ndr_case_id=ndr_a,
            awb="DLV_DS_A",
        )
        session.add(conv)
        await session.commit()
        conv_id = conv.id

        for state in MESSAGE_DELIVERY_STATES:
            session.add(
                ConversationMessage(
                    tms_key_hash=TENANT_A_HASH,
                    conversation_id=conv_id,
                    sender_role="assistant",
                    content=f"state={state}",
                    delivery_state=state,
                )
            )
        await session.commit()

        saved_states = set(
            (
                await session.execute(
                    text(
                        "SELECT delivery_state FROM conversation_messages "
                        "WHERE conversation_id = :cid"
                    ),
                    {"cid": conv_id},
                )
            )
            .scalars()
            .all()
        )
        assert saved_states == {
            "received",
            "sending",
            "sent",
            "persisted",
            "accepted",
            "delivered",
            "read",
            "failed",
        }

        for invalid_state in ("queued", "delivered_fake", "unknown"):
            with pytest.raises(IntegrityError):
                session.add(
                    ConversationMessage(
                        tms_key_hash=TENANT_A_HASH,
                        conversation_id=conv_id,
                        sender_role="assistant",
                        content="bad state",
                        delivery_state=invalid_state,
                    )
                )
                await session.flush()
            await session.rollback()


def test_phase1_workflow_and_delivery_state_machine_foundations() -> None:
    """Verify pure transition helpers for WorkflowStage and expanded MessageDeliveryState."""
    # Legacy delivery transitions remain intact
    assert_valid_delivery_state_transition(
        MessageDeliveryState.SENDING, MessageDeliveryState.SENT
    )
    assert_valid_delivery_state_transition(
        MessageDeliveryState.SENDING, MessageDeliveryState.FAILED
    )
    assert_valid_delivery_state_transition(
        MessageDeliveryState.FAILED, MessageDeliveryState.SENDING
    )
    # New delivery transitions
    assert_valid_delivery_state_transition(
        MessageDeliveryState.PERSISTED, MessageDeliveryState.ACCEPTED
    )
    assert_valid_delivery_state_transition(
        MessageDeliveryState.ACCEPTED, MessageDeliveryState.DELIVERED
    )
    assert_valid_delivery_state_transition(
        MessageDeliveryState.DELIVERED, MessageDeliveryState.READ
    )
    with pytest.raises(InvalidConversationTransitionError):
        assert_valid_delivery_state_transition(
            MessageDeliveryState.PERSISTED, MessageDeliveryState.READ
        )
    with pytest.raises(InvalidConversationTransitionError):
        assert_valid_delivery_state_transition(
            MessageDeliveryState.SENT, MessageDeliveryState.DELIVERED
        )

    # Workflow-stage transitions
    assert_valid_workflow_stage_transition(
        WorkflowStage.INITIAL, WorkflowStage.COLLECTING_DETAILS
    )
    assert_valid_workflow_stage_transition(
        WorkflowStage.AWAITING_CONFIRMATION, WorkflowStage.EXECUTING
    )
    assert_valid_workflow_stage_transition(
        WorkflowStage.EXECUTING, WorkflowStage.AWAITING_RECONCILIATION
    )
    assert_valid_workflow_stage_transition(
        WorkflowStage.AWAITING_RECONCILIATION, WorkflowStage.COMPLETED_RECOVERY
    )
    # Terminal states reject further transitions
    for terminal in (
        WorkflowStage.COMPLETED_RECOVERY,
        WorkflowStage.CLOSED_OPT_OUT,
        WorkflowStage.CLOSED_POLITE,
    ):
        with pytest.raises(InvalidConversationTransitionError):
            assert_valid_workflow_stage_transition(
                terminal, WorkflowStage.COLLECTING_DETAILS
            )
    # Executing cannot jump silently to closed_opt_out before settlement
    with pytest.raises(InvalidConversationTransitionError):
        assert_valid_workflow_stage_transition(
            WorkflowStage.EXECUTING, WorkflowStage.CLOSED_OPT_OUT
        )
