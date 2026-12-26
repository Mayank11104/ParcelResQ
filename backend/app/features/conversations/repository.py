"""Tenant-isolated async PostgreSQL repository for Conversations, Messages, and Notes."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, func, or_, select, text, update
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
from app.features.recovery.models import CustomerOptOut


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
    for_update: bool = False,
) -> tuple[Shipment | None, NdrCase | None]:
    """Load PII-minimized Shipment and optional NdrCase scoped to the tenant."""
    ship_stmt = select(Shipment).where(
        Shipment.id == conversation.shipment_id,
        Shipment.tms_key_hash == tms_key_hash,
    )
    if for_update:
        ship_stmt = ship_stmt.with_for_update()
    shipment = (await session.execute(ship_stmt)).scalar_one_or_none()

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


async def upsert_customer_opt_out_suppression(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    customer_phone_hash: str,
    awb: str,
    tms_operation_id: UUID,
    opted_out_at: datetime,
) -> bool:
    """Persist tenant/phone suppression referencing an existing TmsOperation.

    Reuses the existing `customer_opt_outs` table and `uq_opt_outs_tenant_phone`
    constraint. Returns True if newly inserted, False if already suppressed.
    """
    try:
        stmt = (
            pg_insert(CustomerOptOut)
            .values(
                tms_key_hash=tms_key_hash,
                customer_phone_hash=customer_phone_hash,
                awb=awb,
                tms_operation_id=tms_operation_id,
                opted_out_at=opted_out_at,
            )
            .on_conflict_do_nothing(constraint="uq_opt_outs_tenant_phone")
            .returning(CustomerOptOut.id)
        )
        return (await session.execute(stmt)).scalar_one_or_none() is not None
    except IntegrityError as exc:
        raise _translate_integrity_error(exc) from exc


async def apply_opt_out_closure_to_conversation(
    session: AsyncSession,
    conversation: Conversation,
    *,
    now: datetime,
    active_tms_operation_id: UUID | None = None,
    last_message_at: datetime | None = None,
    last_message_preview: str | None = None,
    unread_operator_count: int | None = None,
) -> Conversation:
    """Close a conversation for STOP/suppression while preserving human takeover fields.

    Clears sensitive pending drafts, pending action slots, reminders, customer
    token hash (and expires token immediately), and processing lease fields
    without implementing Phase 3 lease acquisition/fencing.
    """
    try:
        already_closed = conversation.workflow_stage == "closed_opt_out"
        conversation.workflow_stage = "closed_opt_out"
        conversation.status = "resolved"
        if conversation.resolved_at is None:
            conversation.resolved_at = now
        conversation.customer_token_hash = None
        conversation.customer_token_expires_at = now
        conversation.pending_address_draft_ciphertext = None
        conversation.pending_action_type = None
        conversation.pending_action_fingerprint = None
        conversation.pending_action_payload = None
        conversation.pending_action_expires_at = None
        if not already_closed:
            conversation.pending_action_version = conversation.pending_action_version + 1
            conversation.state_version = conversation.state_version + 1
        conversation.reminder_due_at = None
        conversation.next_reminder_at = None
        conversation.processing_lease_id = None
        conversation.processing_lease_expires_at = None
        # Always advance monotonic fencing generation so any in-flight worker is invalidated
        conversation.lease_generation = conversation.lease_generation + 1
        if active_tms_operation_id is not None:
            conversation.active_tms_operation_id = active_tms_operation_id
        if last_message_at is not None:
            conversation.last_message_at = last_message_at
        if last_message_preview is not None:
            conversation.last_message_preview = last_message_preview
        if unread_operator_count is not None:
            conversation.unread_operator_count = unread_operator_count
        conversation.updated_at = now
        await session.flush()
        await session.refresh(conversation)
        return conversation
    except IntegrityError as exc:
        raise _translate_integrity_error(exc) from exc


# ----------------------------------------------------------------------
# Stage 5.2B Phase 3: Lease Management, Fencing & Authoritative Takeover
# ----------------------------------------------------------------------

_TERMINAL_WORKFLOW_STAGES: tuple[str, ...] = (
    "completed_recovery",
    "closed_opt_out",
    "closed_polite",
)
_PROTECTED_FENCED_FIELDS: frozenset[str] = frozenset(
    {
        "id",
        "tms_key_hash",
        "human_takeover",
        "assigned_operator",
        "taken_over_at",
        "lease_generation",
        "processing_lease_id",
        "processing_lease_expires_at",
    }
)


async def acquire_conversation_lease(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    conversation_id: UUID,
    lease_id: UUID,
    expires_at: datetime,
    now: datetime,
) -> Conversation | None:
    """Atomically acquire or reacquire an expired lease and bump lease_generation.

    Returns the updated Conversation if acquired, or None if another unexpired
    worker owns the lease, the conversation is resolved/terminal, or human takeover
    is active.
    """
    stmt = (
        update(Conversation)
        .where(
            Conversation.tms_key_hash == tms_key_hash,
            Conversation.id == conversation_id,
            Conversation.status != "resolved",
            Conversation.human_takeover.is_(False),
            Conversation.workflow_stage.notin_(_TERMINAL_WORKFLOW_STAGES),
            or_(
                Conversation.processing_lease_id.is_(None),
                Conversation.processing_lease_expires_at.is_(None),
                Conversation.processing_lease_expires_at <= now,
            ),
        )
        .values(
            processing_lease_id=lease_id,
            lease_generation=Conversation.lease_generation + 1,
            processing_lease_expires_at=expires_at,
            updated_at=now,
        )
        .returning(Conversation)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def renew_conversation_lease(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    conversation_id: UUID,
    lease_id: UUID,
    lease_generation: int,
    expires_at: datetime,
    now: datetime,
) -> Conversation | None:
    """Renew an active unexpired lease only if (lease_id, lease_generation) still matches.

    Returns None when the lease expired, was revoked by takeover/STOP, or was
    superseded by a newer worker generation.
    """
    stmt = (
        update(Conversation)
        .where(
            Conversation.tms_key_hash == tms_key_hash,
            Conversation.id == conversation_id,
            Conversation.processing_lease_id == lease_id,
            Conversation.lease_generation == lease_generation,
            Conversation.processing_lease_expires_at > now,
            Conversation.status != "resolved",
            Conversation.human_takeover.is_(False),
            Conversation.workflow_stage.notin_(_TERMINAL_WORKFLOW_STAGES),
        )
        .values(
            processing_lease_expires_at=expires_at,
            updated_at=now,
        )
        .returning(Conversation)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def release_conversation_lease(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    conversation_id: UUID,
    lease_id: UUID,
    lease_generation: int,
    now: datetime,
) -> bool:
    """Safely release a lease only if (lease_id, lease_generation) still matches.

    Never clears a newer worker's lease and never decrements lease_generation or
    alters human_takeover metadata.
    """
    stmt = (
        update(Conversation)
        .where(
            Conversation.tms_key_hash == tms_key_hash,
            Conversation.id == conversation_id,
            Conversation.processing_lease_id == lease_id,
            Conversation.lease_generation == lease_generation,
        )
        .values(
            processing_lease_id=None,
            processing_lease_expires_at=None,
            updated_at=now,
        )
        .returning(Conversation.id)
    )
    return (await session.execute(stmt)).scalar_one_or_none() is not None


async def fenced_update_conversation(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    conversation_id: UUID,
    lease_id: UUID,
    lease_generation: int,
    updates: dict[str, object],
    now: datetime,
    expected_state_version: int | None = None,
    require_unexpired: bool = True,
    increment_state_version: bool = True,
    allow_terminal_stage: bool = True,
) -> Conversation | None:
    """Commit conversation state changes ONLY while fencing token matches.

    Explicitly forbids modifying human_takeover, assigned_operator, taken_over_at,
    or tenant/lease identity fields through automated worker paths.
    """
    forbidden = _PROTECTED_FENCED_FIELDS.intersection(updates.keys())
    if forbidden:
        raise ConversationValidationError(
            f"Automated fenced update cannot modify protected fields: {sorted(forbidden)}"
        )

    conditions = [
        Conversation.tms_key_hash == tms_key_hash,
        Conversation.id == conversation_id,
        Conversation.processing_lease_id == lease_id,
        Conversation.lease_generation == lease_generation,
        Conversation.human_takeover.is_(False),
        Conversation.status != "resolved",
        Conversation.workflow_stage != "closed_opt_out",
    ]
    if require_unexpired:
        conditions.append(Conversation.processing_lease_expires_at > now)
    if expected_state_version is not None:
        conditions.append(Conversation.state_version == expected_state_version)
    if not allow_terminal_stage:
        conditions.append(Conversation.workflow_stage.notin_(_TERMINAL_WORKFLOW_STAGES))

    values: dict[str, object] = {**updates, "updated_at": now}
    if increment_state_version:
        values["state_version"] = Conversation.state_version + 1

    stmt = (
        update(Conversation)
        .where(and_(*conditions))
        .values(**values)
        .returning(Conversation)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def apply_takeover_to_conversation(
    session: AsyncSession,
    conversation: Conversation,
    *,
    assigned_operator: str | None,
    now: datetime,
) -> Conversation:
    """Apply authoritative human takeover, invalidating active leases, tokens, and drafts.

    Preserves workflow_stage when a TMS mutation is already 'executing' or
    'awaiting_reconciliation' so in-flight operations are never falsely treated
    as cancelled.
    """
    try:
        conversation.human_takeover = True
        conversation.assigned_operator = assigned_operator
        conversation.taken_over_at = now
        # Immediately fence out any active worker holding a processing lease
        conversation.processing_lease_id = None
        conversation.processing_lease_expires_at = None
        conversation.lease_generation = conversation.lease_generation + 1
        # Invalidate pending confirmations, drafts, customer tokens, and reminders
        conversation.customer_token_hash = None
        conversation.customer_token_expires_at = now
        conversation.pending_address_draft_ciphertext = None
        conversation.pending_action_type = None
        conversation.pending_action_fingerprint = None
        conversation.pending_action_payload = None
        conversation.pending_action_expires_at = None
        conversation.pending_action_version = conversation.pending_action_version + 1
        conversation.reminder_due_at = None
        conversation.next_reminder_at = None
        conversation.state_version = conversation.state_version + 1
        if conversation.workflow_stage not in (
            "executing",
            "awaiting_reconciliation",
            "completed_recovery",
            "closed_opt_out",
            "closed_polite",
        ):
            conversation.workflow_stage = "escalated"
        conversation.updated_at = now
        await session.flush()
        await session.refresh(conversation)
        return conversation
    except IntegrityError as exc:
        raise _translate_integrity_error(exc) from exc


async def apply_resolution_cleanup_to_conversation(
    session: AsyncSession,
    conversation: Conversation,
    *,
    now: datetime,
) -> Conversation:
    """Finalize conversation resolution while clearing active leases, drafts, and tokens."""
    try:
        conversation.status = "resolved"
        if conversation.resolved_at is None:
            conversation.resolved_at = now
        conversation.processing_lease_id = None
        conversation.processing_lease_expires_at = None
        conversation.lease_generation = conversation.lease_generation + 1
        conversation.customer_token_hash = None
        conversation.customer_token_expires_at = now
        conversation.pending_address_draft_ciphertext = None
        conversation.pending_action_type = None
        conversation.pending_action_fingerprint = None
        conversation.pending_action_payload = None
        conversation.pending_action_expires_at = None
        conversation.pending_action_version = conversation.pending_action_version + 1
        conversation.reminder_due_at = None
        conversation.next_reminder_at = None
        conversation.state_version = conversation.state_version + 1
        conversation.updated_at = now
        await session.flush()
        await session.refresh(conversation)
        return conversation
    except IntegrityError as exc:
        raise _translate_integrity_error(exc) from exc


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
    """Retrieve a Conversation strictly scoped to tms_key_hash.

    When `for_update=True`, `populate_existing=True` ensures the returned ORM
    instance reflects fresh committed PostgreSQL state even under
    `expire_on_commit=False`.
    """
    stmt = select(Conversation).where(
        Conversation.id == conversation_id,
        Conversation.tms_key_hash == tms_key_hash,
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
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


async def count_messages_for_conversation(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    conversation_id: UUID,
) -> int:
    """Count customer-visible messages for a tenant-scoped conversation."""
    stmt = (
        select(func.count())
        .select_from(ConversationMessage)
        .where(
            ConversationMessage.tms_key_hash == tms_key_hash,
            ConversationMessage.conversation_id == conversation_id,
        )
    )
    return int((await session.execute(stmt)).scalar_one())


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


async def count_notes_for_conversation(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    conversation_id: UUID,
) -> int:
    """Count internal operator notes for a tenant-scoped conversation."""
    stmt = (
        select(func.count())
        .select_from(ConversationNote)
        .where(
            ConversationNote.tms_key_hash == tms_key_hash,
            ConversationNote.conversation_id == conversation_id,
        )
    )
    return int((await session.execute(stmt)).scalar_one())
