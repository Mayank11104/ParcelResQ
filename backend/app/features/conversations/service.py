"""Domain service layer for Conversation lifecycle, messaging, notes, and concurrency."""

import logging
import re
from collections.abc import Callable
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.features.conversations.exceptions import (
    ConversationConflictError,
    ConversationNotFoundError,
    ConversationValidationError,
    InvalidConversationTransitionError,
)
from app.features.conversations.models import (
    MAX_MESSAGE_CONTENT_LENGTH,
    MAX_NOTE_LENGTH,
    SUPPORTED_LANGUAGES,
)
from app.features.conversations.repository import (
    create_or_get_conversation,
    get_conversation_by_id,
    get_conversation_by_ndr_case_id,
    get_message_by_id,
    get_message_by_idempotency_key,
    get_tenant_ndr_with_shipment,
    get_tenant_shipment_for_conversation,
    insert_message,
    insert_note,
    list_conversations,
    list_messages_chronological,
    list_notes_chronological,
    update_conversation_fields,
    update_message_delivery_state,
)
from app.features.conversations.schemas import (
    ConversationDetailRecord,
    ConversationListPage,
    ConversationMessageRecord,
    ConversationNoteRecord,
    ConversationSummaryRecord,
    CustomerConversationView,
    to_conversation_summary,
    to_customer_message_record,
    to_message_record,
    to_note_record,
    to_shipment_context,
)
from app.features.conversations.state_machine import (
    ConversationLanguage,
    ConversationStatus,
    MessageDeliveryState,
    MessageSenderRole,
    assert_valid_conversation_transition,
    assert_valid_delivery_state_transition,
)
from app.shared.security import mask_phone, redact_sensitive_text

logger = logging.getLogger(__name__)

MAX_PREVIEW_LENGTH = 160
MAX_IDEMPOTENCY_KEY_LENGTH = 128
MAX_OPERATOR_LABEL_LENGTH = 120

_PHONE_IN_TEXT_PATTERN = re.compile(
    r"(?<!\d)(?:\+?91[\s\-]?)?[6-9]\d{4}[\s\-]?\d{5}(?!\d)"
)


def build_safe_message_preview(content: str, *, max_length: int = MAX_PREVIEW_LENGTH) -> str:
    """Create a PII-minimized, single-line preview for operator inbox lists."""
    collapsed = " ".join(content.split())
    redacted = redact_sensitive_text(collapsed)
    masked = _PHONE_IN_TEXT_PATTERN.sub(
        lambda match: mask_phone(match.group(0)),
        redacted,
    )
    if len(masked) <= max_length:
        return masked
    return f"{masked[: max_length - 3].rstrip()}..."


def _validate_non_empty_text(
    value: str,
    *,
    field_name: str,
    max_length: int,
) -> str:
    if not isinstance(value, str):
        raise ConversationValidationError(f"{field_name} must be a string")
    if not value.strip():
        raise ConversationValidationError(f"{field_name} cannot be empty")
    if len(value) > max_length:
        raise ConversationValidationError(
            f"{field_name} exceeds maximum length of {max_length} characters"
        )
    return value


def _validate_optional_language(language: str | None) -> str | None:
    if language is None:
        return None
    normalized = language.strip().lower()
    try:
        return ConversationLanguage(normalized).value
    except ValueError as exc:
        raise ConversationValidationError(
            f"Unsupported conversation language: {language}"
        ) from exc


def _validate_optional_label(label: str | None, *, field_name: str) -> str | None:
    if label is None:
        return None
    cleaned = " ".join(label.split())
    if not cleaned:
        return None
    if len(cleaned) > MAX_OPERATOR_LABEL_LENGTH:
        raise ConversationValidationError(
            f"{field_name} exceeds {MAX_OPERATOR_LABEL_LENGTH} characters"
        )
    return cleaned


def _validate_idempotency_key(idempotency_key: str | None) -> str | None:
    if idempotency_key is None:
        return None
    cleaned = idempotency_key.strip()
    if not cleaned:
        raise ConversationValidationError("idempotency_key cannot be blank")
    if len(cleaned) > MAX_IDEMPOTENCY_KEY_LENGTH:
        raise ConversationValidationError(
            f"idempotency_key exceeds {MAX_IDEMPOTENCY_KEY_LENGTH} characters"
        )
    return cleaned


def _resolve_initial_language(
    requested_language: str | None,
    ndr_preferred_language: str | None,
) -> str:
    if requested_language is not None:
        return _validate_optional_language(requested_language) or "en"
    if ndr_preferred_language:
        candidate = ndr_preferred_language.strip().lower()
        if candidate in SUPPORTED_LANGUAGES:
            return candidate
    return ConversationLanguage.EN.value


def _next_status_for_message(
    current_status: ConversationStatus,
    sender_role: MessageSenderRole,
) -> str | None:
    """Compute conversation status progression when appending a customer-visible message.

    - customer inbound messages move active/awaiting_customer -> awaiting_operator
    - assistant/operator outbound messages move active/awaiting_operator -> awaiting_customer
    - system messages preserve current status
    """
    if sender_role == MessageSenderRole.CUSTOMER:
        if current_status in (
            ConversationStatus.ACTIVE,
            ConversationStatus.AWAITING_CUSTOMER,
        ):
            return ConversationStatus.AWAITING_OPERATOR.value
        return None

    if sender_role in (MessageSenderRole.ASSISTANT, MessageSenderRole.OPERATOR):
        if current_status in (
            ConversationStatus.ACTIVE,
            ConversationStatus.AWAITING_OPERATOR,
        ):
            return ConversationStatus.AWAITING_CUSTOMER.value
        return None

    return None


class ConversationService:
    """Business orchestration for tenant-isolated Conversations, Messages, and Notes.

    Metadata rules per sender role:
    - customer: delivery_state='received', increments unread_operator_count by 1,
      updates last_message_at, sanitized last_message_preview, and updated_at.
    - assistant: blocked if human_takeover=True; initial delivery_state must be
      'sending' or 'failed' (never 'sent' without external confirmation); keeps
      unread_operator_count unchanged; updates last_message_at and preview.
    - operator: initial delivery_state must be 'sending' or 'failed'; resets
      unread_operator_count to 0; updates last_message_at and preview.
    - system: delivery_state='received'; keeps unread_operator_count unchanged;
      updates last_message_at and preview.
    - internal notes: stored strictly in conversation_notes; NEVER alters
      last_message_at, last_message_preview, unread_operator_count, or customer views.

    Takeover release rule:
    - Releasing takeover sets human_takeover=False and clears assigned_operator and
      taken_over_at so stale operator ownership is not shown once automated handling resumes.
    """

    def __init__(
        self,
        *,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))

    async def create_conversation_from_ndr(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        ndr_case_id: UUID,
        preferred_language: str | None = None,
    ) -> tuple[ConversationSummaryRecord, bool]:
        """Create (or idempotently return) a Conversation derived strictly from a tenant NDR case."""
        if not tms_key_hash:
            raise ConversationValidationError("tms_key_hash is required")

        try:
            ndr_and_ship = await get_tenant_ndr_with_shipment(
                session,
                tms_key_hash=tms_key_hash,
                ndr_case_id=ndr_case_id,
            )
            if ndr_and_ship is None:
                raise ConversationNotFoundError("NDR case not found for tenant")

            ndr_case, shipment = ndr_and_ship
            resolved_lang = _resolve_initial_language(
                preferred_language, ndr_case.preferred_language
            )

            conv, created = await create_or_get_conversation(
                session,
                tms_key_hash=tms_key_hash,
                ndr_case_id=ndr_case.id,
                shipment_id=shipment.id,
                awb=shipment.awb,
                preferred_language=resolved_lang,
                status=ConversationStatus.ACTIVE.value,
            )
            summary = to_conversation_summary(conv)
            await session.commit()
            logger.info(
                "Conversation %s for tenant=%s ndr_case_id=%s created=%s",
                conv.id,
                tms_key_hash[:8],
                ndr_case_id,
                created,
            )
            return summary, created
        except Exception:
            await session.rollback()
            raise

    async def get_conversation_by_id(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
    ) -> ConversationDetailRecord:
        """Retrieve operator-facing conversation details, chronological messages, and notes."""
        conv = await get_conversation_by_id(
            session,
            tms_key_hash=tms_key_hash,
            conversation_id=conversation_id,
        )
        if conv is None:
            raise ConversationNotFoundError("Conversation not found for tenant")

        messages = await list_messages_chronological(
            session,
            tms_key_hash=tms_key_hash,
            conversation_id=conv.id,
        )
        notes = await list_notes_chronological(
            session,
            tms_key_hash=tms_key_hash,
            conversation_id=conv.id,
        )
        shipment, ndr_case = await get_tenant_shipment_for_conversation(
            session,
            tms_key_hash=tms_key_hash,
            conversation=conv,
        )
        return ConversationDetailRecord(
            conversation=to_conversation_summary(conv),
            messages=[to_message_record(m) for m in messages],
            notes=[to_note_record(n) for n in notes],
            shipment_context=to_shipment_context(shipment, ndr_case),
        )

    async def get_conversation_by_ndr_case_id(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        ndr_case_id: UUID,
    ) -> ConversationSummaryRecord:
        """Retrieve a tenant-scoped Conversation summary by its originating NDR case."""
        conv = await get_conversation_by_ndr_case_id(
            session,
            tms_key_hash=tms_key_hash,
            ndr_case_id=ndr_case_id,
        )
        if conv is None:
            raise ConversationNotFoundError("Conversation not found for NDR case")
        return to_conversation_summary(conv)

    async def get_customer_conversation_view(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
    ) -> CustomerConversationView:
        """Retrieve strictly isolated customer conversation view (never includes internal notes)."""
        conv = await get_conversation_by_id(
            session,
            tms_key_hash=tms_key_hash,
            conversation_id=conversation_id,
        )
        if conv is None:
            raise ConversationNotFoundError("Conversation not found for tenant")

        messages = await list_messages_chronological(
            session,
            tms_key_hash=tms_key_hash,
            conversation_id=conv.id,
        )
        return CustomerConversationView(
            id=conv.id,
            awb=conv.awb,
            status=conv.status,
            preferred_language=conv.preferred_language,
            messages=[to_customer_message_record(m) for m in messages],
        )

    async def list_conversations(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        status: str | None = None,
        human_takeover: bool | None = None,
        awb: str | None = None,
        page: int = 1,
        per_page: int = 20,
    ) -> ConversationListPage:
        """List tenant-scoped conversations with validated filters and deterministic pagination."""
        if page < 1:
            raise ConversationValidationError("page must be >= 1")
        if per_page < 1 or per_page > 100:
            raise ConversationValidationError("per_page must be between 1 and 100")

        validated_status: str | None = None
        if status is not None:
            try:
                validated_status = ConversationStatus(status).value
            except ValueError as exc:
                raise ConversationValidationError(
                    f"Invalid conversation status filter: {status}"
                ) from exc

        rows, total = await list_conversations(
            session,
            tms_key_hash=tms_key_hash,
            status=validated_status,
            human_takeover=human_takeover,
            awb=awb.strip() if awb else None,
            page=page,
            per_page=per_page,
        )
        return ConversationListPage(
            items=[to_conversation_summary(c) for c in rows],
            total=total,
            page=page,
            per_page=per_page,
        )

    async def persist_message(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
        sender_role: str,
        content: str,
        language: str | None = None,
        delivery_state: str | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[ConversationMessageRecord, bool]:
        """Persist a validated message and atomically update conversation metadata."""
        try:
            role_enum = MessageSenderRole(sender_role)
        except ValueError as exc:
            raise ConversationValidationError(
                f"Invalid message sender_role: {sender_role}"
            ) from exc

        validated_content = _validate_non_empty_text(
            content, field_name="content", max_length=MAX_MESSAGE_CONTENT_LENGTH
        )
        validated_language = _validate_optional_language(language)
        validated_idem_key = _validate_idempotency_key(idempotency_key)

        if delivery_state is None:
            resolved_state = (
                MessageDeliveryState.RECEIVED
                if role_enum
                in (MessageSenderRole.CUSTOMER, MessageSenderRole.SYSTEM)
                else MessageDeliveryState.SENDING
            )
        else:
            try:
                resolved_state = MessageDeliveryState(delivery_state)
            except ValueError as exc:
                raise ConversationValidationError(
                    f"Invalid message delivery_state: {delivery_state}"
                ) from exc

        if role_enum == MessageSenderRole.CUSTOMER:
            if resolved_state != MessageDeliveryState.RECEIVED:
                raise ConversationValidationError(
                    "Customer inbound messages must use delivery_state='received'"
                )
        elif role_enum == MessageSenderRole.SYSTEM:
            if resolved_state != MessageDeliveryState.RECEIVED:
                raise ConversationValidationError(
                    "System activity messages must use delivery_state='received'"
                )
        else:
            if resolved_state == MessageDeliveryState.SENT:
                raise ConversationValidationError(
                    "Outbound messages cannot be marked 'sent' before external delivery confirmation"
                )
            if resolved_state not in (
                MessageDeliveryState.SENDING,
                MessageDeliveryState.FAILED,
            ):
                raise ConversationValidationError(
                    "Outbound messages must initialize with delivery_state 'sending' or 'failed'"
                )

        try:
            conv = await get_conversation_by_id(
                session,
                tms_key_hash=tms_key_hash,
                conversation_id=conversation_id,
                for_update=True,
            )
            if conv is None:
                raise ConversationNotFoundError("Conversation not found for tenant")

            current_status = ConversationStatus(conv.status)
            if current_status == ConversationStatus.RESOLVED:
                raise InvalidConversationTransitionError(
                    "Resolved conversations cannot accept new messages"
                )

            if role_enum == MessageSenderRole.ASSISTANT and conv.human_takeover:
                raise InvalidConversationTransitionError(
                    "Automated assistant replies are blocked while human takeover is active"
                )

            if validated_idem_key is not None:
                existing = await get_message_by_idempotency_key(
                    session,
                    tms_key_hash=tms_key_hash,
                    conversation_id=conv.id,
                    idempotency_key=validated_idem_key,
                )
                if existing is not None:
                    if (
                        existing.sender_role != role_enum.value
                        or existing.content != validated_content
                        or existing.language != validated_language
                    ):
                        raise ConversationConflictError(
                            "Idempotency key was already used with different message content"
                        )
                    record = to_message_record(existing)
                    await session.commit()
                    return record, False

            inserted, created = await insert_message(
                session,
                tms_key_hash=tms_key_hash,
                conversation_id=conv.id,
                sender_role=role_enum.value,
                content=validated_content,
                language=validated_language,
                delivery_state=resolved_state.value,
                idempotency_key=validated_idem_key,
            )

            if not created:
                if (
                    inserted.sender_role != role_enum.value
                    or inserted.content != validated_content
                    or inserted.language != validated_language
                ):
                    raise ConversationConflictError(
                        "Idempotency key was already used with different message content"
                    )
                record = to_message_record(inserted)
                await session.commit()
                return record, False

            next_unread: int | None = None
            if role_enum == MessageSenderRole.CUSTOMER:
                next_unread = conv.unread_operator_count + 1
            elif role_enum == MessageSenderRole.OPERATOR:
                next_unread = 0

            next_status = _next_status_for_message(current_status, role_enum)

            await update_conversation_fields(
                session,
                conv,
                last_message_at=inserted.created_at,
                last_message_preview=build_safe_message_preview(validated_content),
                unread_operator_count=next_unread,
                status=next_status,
                updated_at=inserted.created_at,
            )

            record = to_message_record(inserted)
            await session.commit()
            logger.info(
                "Persisted conversation message conv_id=%s role=%s created=%s",
                conv.id,
                role_enum.value,
                created,
            )
            return record, True
        except Exception:
            await session.rollback()
            raise

    async def persist_customer_message(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
        content: str,
        language: str | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[ConversationMessageRecord, bool]:
        """Persist an inbound customer message with delivery_state='received'."""
        return await self.persist_message(
            session,
            tms_key_hash=tms_key_hash,
            conversation_id=conversation_id,
            sender_role=MessageSenderRole.CUSTOMER.value,
            content=content,
            language=language,
            delivery_state=MessageDeliveryState.RECEIVED.value,
            idempotency_key=idempotency_key,
        )

    async def persist_assistant_message(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
        content: str,
        language: str | None = None,
        delivery_state: str = MessageDeliveryState.SENDING.value,
        idempotency_key: str | None = None,
    ) -> tuple[ConversationMessageRecord, bool]:
        """Persist an outbound assistant reply (blocked if human takeover or resolved)."""
        return await self.persist_message(
            session,
            tms_key_hash=tms_key_hash,
            conversation_id=conversation_id,
            sender_role=MessageSenderRole.ASSISTANT.value,
            content=content,
            language=language,
            delivery_state=delivery_state,
            idempotency_key=idempotency_key,
        )

    async def persist_operator_message(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
        content: str,
        language: str | None = None,
        delivery_state: str = MessageDeliveryState.SENDING.value,
        idempotency_key: str | None = None,
    ) -> tuple[ConversationMessageRecord, bool]:
        """Persist an outbound operator reply and reset unread operator message count."""
        return await self.persist_message(
            session,
            tms_key_hash=tms_key_hash,
            conversation_id=conversation_id,
            sender_role=MessageSenderRole.OPERATOR.value,
            content=content,
            language=language,
            delivery_state=delivery_state,
            idempotency_key=idempotency_key,
        )

    async def persist_system_message(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
        content: str,
        language: str | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[ConversationMessageRecord, bool]:
        """Persist a timeline system activity message without changing unread counters."""
        return await self.persist_message(
            session,
            tms_key_hash=tms_key_hash,
            conversation_id=conversation_id,
            sender_role=MessageSenderRole.SYSTEM.value,
            content=content,
            language=language,
            delivery_state=MessageDeliveryState.RECEIVED.value,
            idempotency_key=idempotency_key,
        )

    async def mark_message_delivery_state(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
        message_id: UUID,
        delivery_state: str,
        external_confirmation_ref: str | None = None,
    ) -> ConversationMessageRecord:
        """Transition outbound message delivery state once external outcome is known."""
        try:
            target = MessageDeliveryState(delivery_state)
        except ValueError as exc:
            raise ConversationValidationError(
                f"Invalid delivery_state: {delivery_state}"
            ) from exc

        if target == MessageDeliveryState.SENT and (
            not external_confirmation_ref or not external_confirmation_ref.strip()
        ):
            raise ConversationValidationError(
                "external_confirmation_ref is required before marking a message 'sent'"
            )

        try:
            conv = await get_conversation_by_id(
                session,
                tms_key_hash=tms_key_hash,
                conversation_id=conversation_id,
            )
            if conv is None:
                raise ConversationNotFoundError("Conversation not found for tenant")

            message = await get_message_by_id(
                session,
                tms_key_hash=tms_key_hash,
                conversation_id=conversation_id,
                message_id=message_id,
                for_update=True,
            )
            if message is None:
                raise ConversationNotFoundError("Message not found for conversation")

            current = MessageDeliveryState(message.delivery_state)
            assert_valid_delivery_state_transition(current, target)

            updated = await update_message_delivery_state(
                session,
                message,
                delivery_state=target.value,
                updated_at=self._now_fn(),
            )
            record = to_message_record(updated)
            await session.commit()
            return record
        except Exception:
            await session.rollback()
            raise

    async def list_messages(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
    ) -> list[ConversationMessageRecord]:
        """List chronological customer-visible messages (strictly isolated from notes)."""
        conv = await get_conversation_by_id(
            session,
            tms_key_hash=tms_key_hash,
            conversation_id=conversation_id,
        )
        if conv is None:
            raise ConversationNotFoundError("Conversation not found for tenant")

        rows = await list_messages_chronological(
            session,
            tms_key_hash=tms_key_hash,
            conversation_id=conv.id,
        )
        return [to_message_record(r) for r in rows]

    async def add_internal_note(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
        note: str,
        author_label: str | None = None,
    ) -> ConversationNoteRecord:
        """Persist an operator-only internal note without altering conversation message metadata."""
        validated_note = _validate_non_empty_text(
            note, field_name="note", max_length=MAX_NOTE_LENGTH
        )
        validated_author = _validate_optional_label(
            author_label, field_name="author_label"
        )

        try:
            conv = await get_conversation_by_id(
                session,
                tms_key_hash=tms_key_hash,
                conversation_id=conversation_id,
                for_update=True,
            )
            if conv is None:
                raise ConversationNotFoundError("Conversation not found for tenant")

            if ConversationStatus(conv.status) == ConversationStatus.RESOLVED:
                raise InvalidConversationTransitionError(
                    "Resolved conversations cannot accept new internal notes"
                )

            inserted = await insert_note(
                session,
                tms_key_hash=tms_key_hash,
                conversation_id=conv.id,
                note=validated_note,
                author_label=validated_author,
            )
            record = to_note_record(inserted)
            await session.commit()
            logger.info(
                "Added internal note note_id=%s conv_id=%s",
                inserted.id,
                conv.id,
            )
            return record
        except Exception:
            await session.rollback()
            raise

    async def list_internal_notes(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
    ) -> list[ConversationNoteRecord]:
        """List internal operator notes strictly scoped to a tenant-owned conversation."""
        conv = await get_conversation_by_id(
            session,
            tms_key_hash=tms_key_hash,
            conversation_id=conversation_id,
        )
        if conv is None:
            raise ConversationNotFoundError("Conversation not found for tenant")

        rows = await list_notes_chronological(
            session,
            tms_key_hash=tms_key_hash,
            conversation_id=conv.id,
        )
        return [to_note_record(r) for r in rows]

    async def update_conversation_status(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
        target_status: str,
    ) -> ConversationSummaryRecord:
        """Transition conversation status using strict state-machine validation."""
        try:
            target = ConversationStatus(target_status)
        except ValueError as exc:
            raise ConversationValidationError(
                f"Invalid conversation status: {target_status}"
            ) from exc

        try:
            conv = await get_conversation_by_id(
                session,
                tms_key_hash=tms_key_hash,
                conversation_id=conversation_id,
                for_update=True,
            )
            if conv is None:
                raise ConversationNotFoundError("Conversation not found for tenant")

            current = ConversationStatus(conv.status)
            assert_valid_conversation_transition(current, target)

            now = self._now_fn()
            resolved_at = now if target == ConversationStatus.RESOLVED else None
            updated = await update_conversation_fields(
                session,
                conv,
                status=target.value,
                resolved_at=resolved_at,
                updated_at=now,
            )
            summary = to_conversation_summary(updated)
            await session.commit()
            return summary
        except Exception:
            await session.rollback()
            raise

    async def take_over_conversation(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
        assigned_operator: str | None = None,
    ) -> ConversationSummaryRecord:
        """Enable human takeover cleanly while separating operator metadata from status."""
        cleaned_operator = _validate_optional_label(
            assigned_operator, field_name="assigned_operator"
        )

        try:
            conv = await get_conversation_by_id(
                session,
                tms_key_hash=tms_key_hash,
                conversation_id=conversation_id,
                for_update=True,
            )
            if conv is None:
                raise ConversationNotFoundError("Conversation not found for tenant")

            if ConversationStatus(conv.status) == ConversationStatus.RESOLVED:
                raise InvalidConversationTransitionError(
                    "Resolved conversations cannot be taken over"
                )
            if conv.human_takeover:
                raise InvalidConversationTransitionError(
                    "Conversation is already under human takeover"
                )

            now = self._now_fn()
            updated = await update_conversation_fields(
                session,
                conv,
                human_takeover=True,
                assigned_operator=cleaned_operator,
                taken_over_at=now,
                updated_at=now,
            )
            summary = to_conversation_summary(updated)
            await session.commit()
            logger.info(
                "Human takeover enabled conv_id=%s tenant=%s",
                conv.id,
                tms_key_hash[:8],
            )
            return summary
        except Exception:
            await session.rollback()
            raise

    async def release_human_takeover(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
    ) -> ConversationSummaryRecord:
        """Disable human takeover and clear active operator assignment."""
        try:
            conv = await get_conversation_by_id(
                session,
                tms_key_hash=tms_key_hash,
                conversation_id=conversation_id,
                for_update=True,
            )
            if conv is None:
                raise ConversationNotFoundError("Conversation not found for tenant")

            if ConversationStatus(conv.status) == ConversationStatus.RESOLVED:
                raise InvalidConversationTransitionError(
                    "Resolved conversations cannot release human takeover"
                )
            if not conv.human_takeover:
                raise InvalidConversationTransitionError(
                    "Conversation is not currently under human takeover"
                )

            now = self._now_fn()
            updated = await update_conversation_fields(
                session,
                conv,
                human_takeover=False,
                clear_operator_assignment=True,
                clear_taken_over_at=True,
                updated_at=now,
            )
            summary = to_conversation_summary(updated)
            await session.commit()
            logger.info(
                "Human takeover released conv_id=%s tenant=%s",
                conv.id,
                tms_key_hash[:8],
            )
            return summary
        except Exception:
            await session.rollback()
            raise

    async def resolve_conversation(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
    ) -> ConversationSummaryRecord:
        """Transition a non-resolved conversation to terminal 'resolved' state."""
        return await self.update_conversation_status(
            session,
            tms_key_hash=tms_key_hash,
            conversation_id=conversation_id,
            target_status=ConversationStatus.RESOLVED.value,
        )
