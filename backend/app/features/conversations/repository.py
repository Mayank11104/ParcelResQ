"""Tenant-isolated async PostgreSQL repository for Conversations, Messages, and Notes."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.conversations.exceptions import (
    ConversationConflictError,
    ConversationError,
    ConversationNotFoundError,
    ConversationValidationError,
)
from app.features.conversations.models import (
    Conversation,
    ConversationMessage,
    ConversationNote,
)
from app.features.ndr.models import NdrCase, Shipment


def _translate_integrity_error(exc: IntegrityError) -> ConversationError:
    """Translate raw database integrity violations into clean domain exceptions."""
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None)
    constraint_name = getattr(orig, "constraint_name", "") or ""

    if sqlstate == "23505":
        if "idempotency" in constraint_name:
            return ConversationConflictError(
                "Message idempotency key conflict detected"
            )
        if "ndr_case" in constraint_name:
            return ConversationConflictError(
                "A conversation already exists for this NDR case"
            )
        return ConversationConflictError("Conversation uniqueness constraint violated")

    if sqlstate == "23514":
        return ConversationValidationError(
            "Conversation, message, or note payload violated database validation constraints"
        )

    if sqlstate == "23503":
        return ConversationNotFoundError(
            "Referenced shipment, NDR case, or conversation was not found for this tenant"
        )

    return ConversationConflictError("Conversation persistence constraint violated")


async def get_tenant_ndr_with_shipment(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    ndr_case_id: UUID,
) -> tuple[NdrCase, Shipment] | None:
    """Fetch a tenant-scoped NDR case joined with its authoritative Shipment."""
    stmt = (
        select(NdrCase, Shipment)
        .join(
            Shipment,
            (Shipment.id == NdrCase.shipment_id)
            & (Shipment.tms_key_hash == NdrCase.tms_key_hash),
        )
        .where(
            NdrCase.id == ndr_case_id,
            NdrCase.tms_key_hash == tms_key_hash,
        )
    )
    row = (await session.execute(stmt)).one_or_none()
    if row is None:
        return None
    return row[0], row[1]


async def get_tenant_shipment_for_conversation(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    conversation: Conversation,
) -> tuple[Shipment | None, NdrCase | None]:
    """Load PII-minimized Shipment and optional NdrCase scoped to the tenant."""
    shipment = (
        await session.execute(
            select(Shipment).where(
                Shipment.id == conversation.shipment_id,
                Shipment.tms_key_hash == tms_key_hash,
            )
        )
    ).scalar_one_or_none()

    ndr_case: NdrCase | None = None
    if conversation.ndr_case_id is not None:
        ndr_case = (
            await session.execute(
                select(NdrCase).where(
                    NdrCase.id == conversation.ndr_case_id,
                    NdrCase.tms_key_hash == tms_key_hash,
                )
            )
        ).scalar_one_or_none()
    return shipment, ndr_case


async def create_or_get_conversation(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    ndr_case_id: UUID,
    shipment_id: UUID,
    awb: str,
    preferred_language: str,
    status: str = "active",
) -> tuple[Conversation, bool]:
    """Atomically create a Conversation for (tms_key_hash, ndr_case_id) or fetch existing."""
    try:
        insert_stmt = (
            pg_insert(Conversation)
            .values(
                tms_key_hash=tms_key_hash,
                ndr_case_id=ndr_case_id,
                shipment_id=shipment_id,
                awb=awb,
                status=status,
                human_takeover=False,
                preferred_language=preferred_language,
                unread_operator_count=0,
            )
            .on_conflict_do_nothing(constraint="uq_conversations_tenant_ndr_case")
            .returning(Conversation.id)
        )
        inserted_id = (await session.execute(insert_stmt)).scalar_one_or_none()

        select_stmt = (
            select(Conversation)
            .where(
                Conversation.tms_key_hash == tms_key_hash,
                Conversation.ndr_case_id == ndr_case_id,
            )
            .with_for_update()
        )
        conv = (await session.execute(select_stmt)).scalar_one()
        return conv, inserted_id is not None
    except IntegrityError as exc:
        raise _translate_integrity_error(exc) from exc


async def get_conversation_by_id(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    conversation_id: UUID,
    for_update: bool = False,
) -> Conversation | None:
    """Retrieve a Conversation strictly scoped to tms_key_hash."""
    stmt = select(Conversation).where(
        Conversation.id == conversation_id,
        Conversation.tms_key_hash == tms_key_hash,
    )
    if for_update:
        stmt = stmt.with_for_update()
    return (await session.execute(stmt)).scalar_one_or_none()


async def get_conversation_by_ndr_case_id(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    ndr_case_id: UUID,
    for_update: bool = False,
) -> Conversation | None:
    """Retrieve a Conversation by NDR case ID strictly scoped to tms_key_hash."""
    stmt = select(Conversation).where(
        Conversation.ndr_case_id == ndr_case_id,
        Conversation.tms_key_hash == tms_key_hash,
    )
    if for_update:
        stmt = stmt.with_for_update()
    return (await session.execute(stmt)).scalar_one_or_none()


async def list_conversations(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    status: str | None = None,
    human_takeover: bool | None = None,
    awb: str | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[list[Conversation], int]:
    """List tenant-scoped Conversations with deterministic activity pagination."""
    conditions = [Conversation.tms_key_hash == tms_key_hash]
    if status is not None:
        conditions.append(Conversation.status == status)
    if human_takeover is not None:
        conditions.append(Conversation.human_takeover.is_(human_takeover))
    if awb is not None:
        conditions.append(Conversation.awb == awb)

    total = int(
        (
            await session.execute(
                select(func.count()).select_from(Conversation).where(*conditions)
            )
        ).scalar_one()
    )

    offset = (page - 1) * per_page
    stmt = (
        select(Conversation)
        .where(*conditions)
        .order_by(
            Conversation.last_message_at.desc().nulls_last(),
            Conversation.created_at.desc(),
            Conversation.id.asc(),
        )
        .offset(offset)
        .limit(per_page)
    )
    rows = list((await session.execute(stmt)).scalars().all())
    return rows, total


async def get_message_by_idempotency_key(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    conversation_id: UUID,
    idempotency_key: str,
) -> ConversationMessage | None:
    """Retrieve a message by tenant, conversation, and idempotency key."""
    stmt = select(ConversationMessage).where(
        ConversationMessage.tms_key_hash == tms_key_hash,
        ConversationMessage.conversation_id == conversation_id,
        ConversationMessage.idempotency_key == idempotency_key,
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def get_message_by_id(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    conversation_id: UUID,
    message_id: UUID,
    for_update: bool = False,
) -> ConversationMessage | None:
    """Retrieve a single message scoped to tenant and conversation."""
    stmt = select(ConversationMessage).where(
        ConversationMessage.id == message_id,
        ConversationMessage.conversation_id == conversation_id,
        ConversationMessage.tms_key_hash == tms_key_hash,
    )
    if for_update:
        stmt = stmt.with_for_update()
    return (await session.execute(stmt)).scalar_one_or_none()


async def insert_message(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    conversation_id: UUID,
    sender_role: str,
    content: str,
    language: str | None,
    delivery_state: str,
    idempotency_key: str | None,
) -> tuple[ConversationMessage, bool]:
    """Persist a message atomically, honoring optional partial idempotency key uniqueness."""
    try:
        if idempotency_key is not None:
            insert_stmt = (
                pg_insert(ConversationMessage)
                .values(
                    tms_key_hash=tms_key_hash,
                    conversation_id=conversation_id,
                    sender_role=sender_role,
                    content=content,
                    language=language,
                    delivery_state=delivery_state,
                    idempotency_key=idempotency_key,
                )
                .on_conflict_do_nothing(
                    index_elements=[
                        "tms_key_hash",
                        "conversation_id",
                        "idempotency_key",
                    ],
                    index_where=text("idempotency_key IS NOT NULL"),
                )
                .returning(ConversationMessage)
            )
            inserted = (await session.execute(insert_stmt)).scalar_one_or_none()
            if inserted is not None:
                return inserted, True

            existing = await get_message_by_idempotency_key(
                session,
                tms_key_hash=tms_key_hash,
                conversation_id=conversation_id,
                idempotency_key=idempotency_key,
            )
            if existing is None:
                raise ConversationConflictError(
                    "Concurrent message idempotency conflict could not be resolved"
                )
            return existing, False

        insert_stmt = (
            pg_insert(ConversationMessage)
            .values(
                tms_key_hash=tms_key_hash,
                conversation_id=conversation_id,
                sender_role=sender_role,
                content=content,
                language=language,
                delivery_state=delivery_state,
                idempotency_key=None,
            )
            .returning(ConversationMessage)
        )
        inserted = (await session.execute(insert_stmt)).scalar_one()
        return inserted, True
    except IntegrityError as exc:
        raise _translate_integrity_error(exc) from exc


async def update_conversation_fields(
    session: AsyncSession,
    conversation: Conversation,
    *,
    last_message_at: datetime | None = None,
    last_message_preview: str | None = None,
    unread_operator_count: int | None = None,
    status: str | None = None,
    human_takeover: bool | None = None,
    assigned_operator: str | None = None,
    clear_operator_assignment: bool = False,
    taken_over_at: datetime | None = None,
    clear_taken_over_at: bool = False,
    resolved_at: datetime | None = None,
    updated_at: datetime | None = None,
) -> Conversation:
    """Apply tracked field mutations to a locked Conversation inside current transaction."""
    try:
        if last_message_at is not None:
            conversation.last_message_at = last_message_at
        if last_message_preview is not None:
            conversation.last_message_preview = last_message_preview
        if unread_operator_count is not None:
            conversation.unread_operator_count = unread_operator_count
        if status is not None:
            conversation.status = status
        if human_takeover is not None:
            conversation.human_takeover = human_takeover
        if clear_operator_assignment:
            conversation.assigned_operator = None
        elif assigned_operator is not None:
            conversation.assigned_operator = assigned_operator
        if clear_taken_over_at:
            conversation.taken_over_at = None
        elif taken_over_at is not None:
            conversation.taken_over_at = taken_over_at
        if resolved_at is not None:
            conversation.resolved_at = resolved_at
        if updated_at is not None:
            conversation.updated_at = updated_at
        await session.flush()
        await session.refresh(conversation)
        return conversation
    except IntegrityError as exc:
        raise _translate_integrity_error(exc) from exc


async def update_message_delivery_state(
    session: AsyncSession,
    message: ConversationMessage,
    *,
    delivery_state: str,
    updated_at: datetime,
) -> ConversationMessage:
    """Persist delivery state change for a locked ConversationMessage."""
    try:
        message.delivery_state = delivery_state
        message.updated_at = updated_at
        await session.flush()
        await session.refresh(message)
        return message
    except IntegrityError as exc:
        raise _translate_integrity_error(exc) from exc


async def list_messages_chronological(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    conversation_id: UUID,
    limit: int | None = None,
    offset: int = 0,
) -> list[ConversationMessage]:
    """Retrieve customer-visible messages in strict chronological order (never notes)."""
    stmt = (
        select(ConversationMessage)
        .where(
            ConversationMessage.tms_key_hash == tms_key_hash,
            ConversationMessage.conversation_id == conversation_id,
        )
        .order_by(
            ConversationMessage.created_at.asc(),
            ConversationMessage.id.asc(),
        )
        .offset(offset)
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    return list((await session.execute(stmt)).scalars().all())


async def insert_note(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    conversation_id: UUID,
    note: str,
    author_label: str | None = None,
) -> ConversationNote:
    """Insert an internal operator note cleanly isolated from message metadata."""
    try:
        stmt = (
            pg_insert(ConversationNote)
            .values(
                tms_key_hash=tms_key_hash,
                conversation_id=conversation_id,
                note=note,
                author_label=author_label,
            )
            .returning(ConversationNote)
        )
        return (await session.execute(stmt)).scalar_one()
    except IntegrityError as exc:
        raise _translate_integrity_error(exc) from exc


async def list_notes_chronological(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    conversation_id: UUID,
    limit: int | None = None,
    offset: int = 0,
) -> list[ConversationNote]:
    """Retrieve internal operator notes strictly scoped to tenant and conversation."""
    stmt = (
        select(ConversationNote)
        .where(
            ConversationNote.tms_key_hash == tms_key_hash,
            ConversationNote.conversation_id == conversation_id,
        )
        .order_by(
            ConversationNote.created_at.asc(),
            ConversationNote.id.asc(),
        )
        .offset(offset)
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    return list((await session.execute(stmt)).scalars().all())
