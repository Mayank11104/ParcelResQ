"""Domain service layer for Conversation lifecycle, messaging, notes, and concurrency."""

import copy
import json
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.features.conversations.crypto import (
    AddressDraftEncryptionError,
    decrypt_address_draft,
)
from app.features.conversations.customer_security import (
    generate_customer_access_token,
)
from app.features.conversations.message_crypto import (
    decrypt_message_content,
    encrypt_message_content,
)

from app.features.conversations.exceptions import (
    ConfirmationRejectedError,
    ConversationConflictError,
    ConversationLeaseConflictError,
    ConversationNotFoundError,
    ConversationValidationError,
    InvalidConversationTransitionError,
    StaleLeaseError,
)
from app.features.conversations.leases import DEFAULT_LEASE_TTL_SECONDS
from app.features.conversations.models import (
    MAX_MESSAGE_CONTENT_LENGTH,
    MAX_NOTE_LENGTH,
    SUPPORTED_LANGUAGES,
)
from app.features.conversations.repository import (
    acquire_conversation_lease,
    apply_opt_out_closure_to_conversation,
    apply_resolution_cleanup_to_conversation,
    apply_takeover_to_conversation,
    count_messages_for_conversation,
    count_notes_for_conversation,
    create_or_get_conversation,
    fenced_update_conversation,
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
    release_conversation_lease,
    renew_conversation_lease,
    update_conversation_fields,
    update_message_delivery_state,
    upsert_customer_opt_out_suppression,
)
from app.features.conversations.schemas import (
    ConfirmedExecutionResult,
    ConversationDetailRecord,
    ConversationLeaseRecord,
    ConversationListPage,
    ConversationMessageRecord,
    ConversationNoteRecord,
    ConversationSummaryRecord,
    CustomerConversationView,
    ExecutionClaimRecord,
    InboundCustomerMessageResult,
    PendingActionConfirmationRequest,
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
    PendingActionType,
    WorkflowStage,
    assert_valid_conversation_transition,
    assert_valid_delivery_state_transition,
    assert_valid_workflow_stage_transition,
)
from app.features.recovery.repository import (
    claim_pending_operation,
    compute_request_fingerprint,
    create_or_get_operation,
    finalize_operation,
    get_operation_by_id,
    is_customer_opted_out,
    sanitize_request_payload,
)
from app.features.recovery.service import RecoveryService
from app.features.recovery.state_machine import (
    TERMINAL_OPERATION_STATUSES,
    OperationStatus,
)
from app.integrations.dellivery_tms import (
    AddressUpdateRequest,
    DelliveryTMSClient,
    PaymentModeRequest,
    ReattemptRequest,
    RtoRequest,
    TMSOperationResult,
    generate_idempotency_key,
)
from app.shared.dependencies import TenantContext
from app.shared.enums import RequestPriority
from app.shared.security import constant_time_equals, mask_phone, redact_sensitive_text

logger = logging.getLogger(__name__)

MAX_PREVIEW_LENGTH = 160
MAX_IDEMPOTENCY_KEY_LENGTH = 128
MAX_OPERATOR_LABEL_LENGTH = 120

_PHONE_IN_TEXT_PATTERN = re.compile(
    r"(?<!\d)(?:\+?91[\s\-]?)?[6-9]\d{4}[\s\-]?\d{5}(?!\d)"
)

# Exact normalized opt-out command phrases (avoids false positives like "near bus stop").
_STOP_COMMAND_PHRASES: frozenset[str] = frozenset(
    {
        "stop",
        "stop messaging",
        "stop messages",
        "stop sending",
        "stop sending messages",
        "unsubscribe",
        "opt out",
        "opt-out",
        "do not message",
        "do not text",
        "dont message",
        "don't message",
        "remove me",
        "band karo",
        "band kro",
        "stop karo",
        "msg band karo",
        "message band karo",
        "bhejna band karo",
        "stop bhejna band karo",
        "बंद करो",
        "मैसेज बंद करो",
        "संदेश बंद करो",
        "रोको",
        "நிறுத்து",
        "நிறுத்துங்கள்",
        "மெசேஜ் வேண்டாம்",
    }
)

_OPT_OUT_CONFIRMATIONS: dict[str, str] = {
    "en": "You have been opted out of automated delivery messages. You will not receive further automated follow-ups.",
    "hi": "आपको स्वचालित डिलीवरी संदेशों से हटा दिया गया है। अब आपको आगे स्वचालित संदेश नहीं भेजे जाएंगे।",
    "hinglish": "Aapko automated delivery messages se opt out kar diya gaya hai. Ab aapko aage automated follow-ups nahi aayenge.",
    "ta": "தானியங்கி டெலிவரி செய்திகளிலிருந்து நீங்கள் நீக்கப்பட்டுள்ளீர்கள். இனி தானியங்கி செய்திகள் அனுப்பப்படாது.",
}


def detect_stop_command(content: str) -> bool:
    """Deterministically detect explicit multilingual STOP/opt-out commands."""
    if not isinstance(content, str):
        return False
    normalized = " ".join(content.strip().lower().split())
    normalized = normalized.strip(".,!?;:\"'()[]")
    return normalized in _STOP_COMMAND_PHRASES


def _build_opt_out_confirmation(language: str | None) -> str:
    if language and language in _OPT_OUT_CONFIRMATIONS:
        return _OPT_OUT_CONFIRMATIONS[language]
    return _OPT_OUT_CONFIRMATIONS["en"]


def _canonical_json(payload: dict[str, object]) -> str:
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )


def compute_pending_action_fingerprint(
    action_type: str,
    awb: str,
    ndr_case_id: UUID | None,
    payload: dict[str, object],
) -> str:
    """Compute canonical SHA-256 fingerprint for a persisted pending recovery action.

    Delegates directly to Recovery's `compute_request_fingerprint` so confirmation
    binding and TMS ledger fingerprinting share a single canonical format.
    """
    tms_op_type = (
        "payment_mode"
        if action_type == PendingActionType.PREPAID.value
        else action_type
    )
    return compute_request_fingerprint(tms_op_type, awb, ndr_case_id, payload)


def _validate_tms_payload_for_action(
    tms_op_type: str, payload: dict[str, object]
) -> None:
    """Validate TMS request DTO strictly inside Tx2 before claiming IN_PROGRESS."""
    try:
        if tms_op_type == "reattempt":
            ReattemptRequest.model_validate(payload)
        elif tms_op_type == "address":
            AddressUpdateRequest.model_validate(payload)
        elif tms_op_type == "payment_mode":
            if payload:
                PaymentModeRequest.model_validate(payload)
        elif tms_op_type == "rto":
            RtoRequest.model_validate(payload)
        else:
            raise ConfirmationRejectedError(
                f"Unsupported execution claim operation_type: {tms_op_type}"
            )
    except ValidationError as exc:
        raise ConfirmationRejectedError(
            "Confirmation rejected: persisted action payload failed TMS schema validation"
        ) from exc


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
        settings: Settings | None = None,
    ) -> None:
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self._settings = settings

    def _effective_settings(self) -> Settings:
        return self._settings if self._settings is not None else get_settings()

    def _encrypt_message(
        self,
        plaintext: str,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
        sender_role: str,
    ) -> str:
        return encrypt_message_content(
            plaintext,
            tms_key_hash=tms_key_hash,
            conversation_id=conversation_id,
            sender_role=sender_role,
            settings=self._effective_settings(),
        )

    def _decrypt_message_text(
        self,
        stored_content: str,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
        sender_role: str,
    ) -> str:
        return decrypt_message_content(
            stored_content,
            tms_key_hash=tms_key_hash,
            conversation_id=conversation_id,
            sender_role=sender_role,
            settings=self._effective_settings(),
            allow_legacy_plaintext=True,
        ).plaintext

    def _to_decrypted_message_record(
        self, msg, *, tms_key_hash: str
    ) -> ConversationMessageRecord:
        plain = self._decrypt_message_text(
            msg.content,
            tms_key_hash=tms_key_hash,
            conversation_id=msg.conversation_id,
            sender_role=msg.sender_role,
        )
        return ConversationMessageRecord(
            id=msg.id,
            conversation_id=msg.conversation_id,
            sender_role=msg.sender_role,
            content=plain,
            language=msg.language,
            delivery_state=msg.delivery_state,
            idempotency_key=msg.idempotency_key,
            created_at=msg.created_at,
            updated_at=msg.updated_at,
        )

    def _to_decrypted_customer_message_record(
        self, msg, *, tms_key_hash: str
    ):
        from app.features.conversations.schemas import CustomerChatMessageRecord

        plain = self._decrypt_message_text(
            msg.content,
            tms_key_hash=tms_key_hash,
            conversation_id=msg.conversation_id,
            sender_role=msg.sender_role,
        )
        return CustomerChatMessageRecord(
            id=msg.id,
            sender_role=msg.sender_role,
            content=plain,
            language=msg.language,
            delivery_state=msg.delivery_state,
            created_at=msg.created_at,
        )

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
            messages=[
                self._to_decrypted_message_record(m, tms_key_hash=tms_key_hash)
                for m in messages
            ],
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
            messages=[
                self._to_decrypted_customer_message_record(
                    m, tms_key_hash=tms_key_hash
                )
                for m in messages
            ],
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
            if (
                role_enum == MessageSenderRole.ASSISTANT
                and conv.workflow_stage == WorkflowStage.CLOSED_OPT_OUT.value
            ):
                raise InvalidConversationTransitionError(
                    "Automated assistant replies are blocked because the customer has opted out"
                )
            if current_status == ConversationStatus.RESOLVED:
                raise InvalidConversationTransitionError(
                    "Resolved conversations cannot accept new messages"
                )

            if role_enum == MessageSenderRole.ASSISTANT:
                if conv.human_takeover:
                    raise InvalidConversationTransitionError(
                        "Automated assistant replies are blocked while human takeover is active"
                    )
                if conv.workflow_stage == WorkflowStage.CLOSED_OPT_OUT.value:
                    raise InvalidConversationTransitionError(
                        "Automated assistant replies are blocked because the customer has opted out"
                    )
                shipment, _ = await get_tenant_shipment_for_conversation(
                    session, tms_key_hash=tms_key_hash, conversation=conv
                )
                if shipment is not None and (
                    shipment.opted_out
                    or await is_customer_opted_out(
                        session,
                        tms_key_hash=tms_key_hash,
                        customer_phone_hash=shipment.customer_phone_hash,
                    )
                ):
                    raise InvalidConversationTransitionError(
                        "Automated assistant replies are blocked because the customer has opted out"
                    )

            if validated_idem_key is not None:
                existing = await get_message_by_idempotency_key(
                    session,
                    tms_key_hash=tms_key_hash,
                    conversation_id=conv.id,
                    idempotency_key=validated_idem_key,
                )
                if existing is not None:
                    existing_plain = self._decrypt_message_text(
                        existing.content,
                        tms_key_hash=tms_key_hash,
                        conversation_id=conv.id,
                        sender_role=existing.sender_role,
                    )
                    if (
                        existing.sender_role != role_enum.value
                        or existing_plain != validated_content
                        or existing.language != validated_language
                    ):
                        raise ConversationConflictError(
                            "Idempotency key was already used with different message content"
                        )
                    record = self._to_decrypted_message_record(
                        existing, tms_key_hash=tms_key_hash
                    )
                    await session.commit()
                    return record, False

            encrypted_content = self._encrypt_message(
                validated_content,
                tms_key_hash=tms_key_hash,
                conversation_id=conv.id,
                sender_role=role_enum.value,
            )
            inserted, created = await insert_message(
                session,
                tms_key_hash=tms_key_hash,
                conversation_id=conv.id,
                sender_role=role_enum.value,
                content=encrypted_content,
                language=validated_language,
                delivery_state=resolved_state.value,
                idempotency_key=validated_idem_key,
            )

            if not created:
                inserted_plain = self._decrypt_message_text(
                    inserted.content,
                    tms_key_hash=tms_key_hash,
                    conversation_id=conv.id,
                    sender_role=inserted.sender_role,
                )
                if (
                    inserted.sender_role != role_enum.value
                    or inserted_plain != validated_content
                    or inserted.language != validated_language
                ):
                    raise ConversationConflictError(
                        "Idempotency key was already used with different message content"
                    )
                record = self._to_decrypted_message_record(
                    inserted, tms_key_hash=tms_key_hash
                )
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

            record = self._to_decrypted_message_record(
                inserted, tms_key_hash=tms_key_hash
            )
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

    async def handle_inbound_customer_message(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
        content: str,
        language: str | None = None,
        idempotency_key: str | None = None,
        tms_client: DelliveryTMSClient | None = None,
        tenant: TenantContext | None = None,
        dispatch_tms: bool = True,
        recovery_service: RecoveryService | None = None,
        lease_id: UUID | None = None,
        lease_generation: int | None = None,
    ) -> InboundCustomerMessageResult:
        """Process an inbound customer turn with local-first STOP and opt-out suppression.

        STOP fast-path (`Tx_STOP` commits BEFORE any external TMS HTTP call):
        1. Persists inbound STOP message (idempotently when key provided).
        2. Creates/retrieves durable TmsOperation(operation_type='opt_out', PENDING).
        3. Upserts CustomerOptOut keyed by (tms_key_hash, customer_phone_hash).
        4. Sets Shipment.opted_out = True.
        5. Closes Conversation (`workflow_stage='closed_opt_out'`, `status='resolved'`,
           clears/expires customer token, clears encrypted draft & pending slots,
           releases lease fields, increments `state_version`, preserves `human_takeover`).
        6. Persists AT MOST ONE customer-facing opt-out confirmation (`delivery_state='persisted'`).
        7. Commits Tx_STOP, then optionally dispatches POST /opt-out outside any DB lock.

        Cross-shipment suppression: any subsequent inbound message from a customer
        whose phone hash exists in `customer_opt_outs` (or `shipment.opted_out=True`)
        is recorded for audit without assistant replies, reminders, or LLM calls.
        """
        if not tms_key_hash:
            raise ConversationValidationError("tms_key_hash is required")
        if tenant is not None and tenant.tms_key_hash != tms_key_hash:
            raise ConversationValidationError("Tenant context does not match conversation scope")

        validated_content = _validate_non_empty_text(
            content, field_name="content", max_length=MAX_MESSAGE_CONTENT_LENGTH
        )
        validated_language = _validate_optional_language(language)
        validated_idem_key = _validate_idempotency_key(idempotency_key)
        is_stop = detect_stop_command(validated_content)

        # Fast-check suppression state before deciding STOP vs normal inbound path
        try:
            conv = await get_conversation_by_id(
                session,
                tms_key_hash=tms_key_hash,
                conversation_id=conversation_id,
                for_update=True,
            )
            if conv is None:
                raise ConversationNotFoundError("Conversation not found for tenant")

            # Read Shipment WITHOUT FOR UPDATE first so lock order stays strictly
            # conversations -> tms_operations -> shipments (matches finalize_operation()
            # and eliminates AB-BA deadlocks under concurrent STOP + dispatch).
            shipment, _ = await get_tenant_shipment_for_conversation(
                session,
                tms_key_hash=tms_key_hash,
                conversation=conv,
                for_update=False,
            )
            if shipment is None:
                raise ConversationNotFoundError("Shipment not found for conversation")

            already_opted_out = (
                conv.workflow_stage == WorkflowStage.CLOSED_OPT_OUT.value
                or shipment.opted_out
                or await is_customer_opted_out(
                    session,
                    tms_key_hash=tms_key_hash,
                    customer_phone_hash=shipment.customer_phone_hash,
                )
            )

            # Normal non-STOP, non-opted-out path commits atomically under the
            # same FOR UPDATE lock so lease fencing cannot be bypassed by a
            # takeover/expiry/STOP arriving between check and insert.
            if not is_stop and not already_opted_out:
                if (lease_id is None) != (lease_generation is None):
                    raise ConversationValidationError(
                        "lease_id and lease_generation must be provided together"
                    )
                if lease_id is not None and lease_generation is not None:
                    now_check = self._now_fn()
                    if now_check.tzinfo is None:
                        now_check = now_check.replace(tzinfo=timezone.utc)
                    lease_exp = conv.processing_lease_expires_at
                    if lease_exp is not None and lease_exp.tzinfo is None:
                        lease_exp = lease_exp.replace(tzinfo=timezone.utc)
                    if (
                        conv.processing_lease_id != lease_id
                        or conv.lease_generation != lease_generation
                        or lease_exp is None
                        or lease_exp <= now_check
                        or conv.human_takeover
                    ):
                        raise StaleLeaseError(
                            "Worker lease is expired, revoked, or superseded before message commit"
                        )
                current_status = ConversationStatus(conv.status)
                if current_status == ConversationStatus.RESOLVED:
                    raise InvalidConversationTransitionError(
                        "Resolved conversations cannot accept new messages"
                    )
                llm_allowed = not conv.human_takeover

                if validated_idem_key is not None:
                    existing_normal = await get_message_by_idempotency_key(
                        session,
                        tms_key_hash=tms_key_hash,
                        conversation_id=conv.id,
                        idempotency_key=validated_idem_key,
                    )
                    if existing_normal is not None:
                        existing_norm_plain = self._decrypt_message_text(
                            existing_normal.content,
                            tms_key_hash=tms_key_hash,
                            conversation_id=conv.id,
                            sender_role=existing_normal.sender_role,
                        )
                        if (
                            existing_normal.sender_role != MessageSenderRole.CUSTOMER.value
                            or existing_norm_plain != validated_content
                            or existing_normal.language != validated_language
                        ):
                            raise ConversationConflictError(
                                "Idempotency key was already used with different message content"
                            )
                        msg_rec = self._to_decrypted_message_record(
                            existing_normal, tms_key_hash=tms_key_hash
                        )
                        await session.commit()
                        return InboundCustomerMessageResult(
                            message=msg_rec,
                            confirmation_message=None,
                            confirmation_created=False,
                            message_created=False,
                            is_stop=False,
                            suppressed=False,
                            llm_allowed=llm_allowed,
                            opt_out_operation_id=None,
                        )

                encrypted_normal = self._encrypt_message(
                    validated_content,
                    tms_key_hash=tms_key_hash,
                    conversation_id=conv.id,
                    sender_role=MessageSenderRole.CUSTOMER.value,
                )
                inserted, created = await insert_message(
                    session,
                    tms_key_hash=tms_key_hash,
                    conversation_id=conv.id,
                    sender_role=MessageSenderRole.CUSTOMER.value,
                    content=encrypted_normal,
                    language=validated_language,
                    delivery_state=MessageDeliveryState.RECEIVED.value,
                    idempotency_key=validated_idem_key,
                )
                if not created:
                    inserted_norm_plain = self._decrypt_message_text(
                        inserted.content,
                        tms_key_hash=tms_key_hash,
                        conversation_id=conv.id,
                        sender_role=inserted.sender_role,
                    )
                    if (
                        inserted.sender_role != MessageSenderRole.CUSTOMER.value
                        or inserted_norm_plain != validated_content
                        or inserted.language != validated_language
                    ):
                        raise ConversationConflictError(
                            "Idempotency key was already used with different message content"
                        )
                    msg_rec = self._to_decrypted_message_record(
                        inserted, tms_key_hash=tms_key_hash
                    )
                    await session.commit()
                    return InboundCustomerMessageResult(
                        message=msg_rec,
                        confirmation_message=None,
                        confirmation_created=False,
                        message_created=False,
                        is_stop=False,
                        suppressed=False,
                        llm_allowed=llm_allowed,
                        opt_out_operation_id=None,
                    )

                next_status = _next_status_for_message(
                    current_status, MessageSenderRole.CUSTOMER
                )
                # Customer responded: immediately cancel any pending reminder schedule
                conv.reminder_due_at = None
                conv.next_reminder_at = None
                await update_conversation_fields(
                    session,
                    conv,
                    last_message_at=inserted.created_at,
                    last_message_preview=build_safe_message_preview(validated_content),
                    unread_operator_count=conv.unread_operator_count + 1,
                    status=next_status,
                    updated_at=inserted.created_at,
                )
                msg_rec = self._to_decrypted_message_record(
                    inserted, tms_key_hash=tms_key_hash
                )
                await session.commit()
                return InboundCustomerMessageResult(
                    message=msg_rec,
                    confirmation_message=None,
                    confirmation_created=False,
                    message_created=True,
                    is_stop=False,
                    suppressed=False,
                    llm_allowed=llm_allowed,
                    opt_out_operation_id=None,
                )

            now = self._now_fn()

            # Check existing inbound idempotency key inside lock
            existing_msg = None
            if validated_idem_key is not None:
                existing_msg = await get_message_by_idempotency_key(
                    session,
                    tms_key_hash=tms_key_hash,
                    conversation_id=conv.id,
                    idempotency_key=validated_idem_key,
                )
                if existing_msg is not None:
                    existing_plain_stop = self._decrypt_message_text(
                        existing_msg.content,
                        tms_key_hash=tms_key_hash,
                        conversation_id=conv.id,
                        sender_role=existing_msg.sender_role,
                    )
                    if (
                        existing_msg.sender_role != MessageSenderRole.CUSTOMER.value
                        or existing_plain_stop != validated_content
                        or existing_msg.language != validated_language
                    ):
                        raise ConversationConflictError(
                            "Idempotency key was already used with different message content"
                        )

            if existing_msg is not None:
                inbound_msg = existing_msg
                inbound_created = False
            else:
                encrypted_inbound = self._encrypt_message(
                    validated_content,
                    tms_key_hash=tms_key_hash,
                    conversation_id=conv.id,
                    sender_role=MessageSenderRole.CUSTOMER.value,
                )
                inbound_msg, inbound_created = await insert_message(
                    session,
                    tms_key_hash=tms_key_hash,
                    conversation_id=conv.id,
                    sender_role=MessageSenderRole.CUSTOMER.value,
                    content=encrypted_inbound,
                    language=validated_language,
                    delivery_state=MessageDeliveryState.RECEIVED.value,
                    idempotency_key=validated_idem_key,
                )

            # Non-STOP inbound from already opted-out customer: audit only, zero replies/reminders
            if not is_stop and already_opted_out:
                await apply_opt_out_closure_to_conversation(
                    session,
                    conv,
                    now=now,
                    last_message_at=inbound_msg.created_at if inbound_created else None,
                    last_message_preview=(
                        build_safe_message_preview(validated_content)
                        if inbound_created
                        else None
                    ),
                )
                msg_rec = self._to_decrypted_message_record(
                    inbound_msg, tms_key_hash=tms_key_hash
                )
                await session.commit()
                return InboundCustomerMessageResult(
                    message=msg_rec,
                    confirmation_message=None,
                    confirmation_created=False,
                    message_created=inbound_created,
                    is_stop=False,
                    suppressed=True,
                    llm_allowed=False,
                    opt_out_operation_id=None,
                )

            # ---- Atomic Local-First Tx_STOP ----
            canonical_payload: dict[str, object] = {}
            opt_out_key = generate_idempotency_key(
                "opt_out",
                shipment.awb,
                f"stop:{shipment.customer_phone_hash}",
                canonical_payload,
            )
            # Keep fingerprint invariant to later NDR deletion (ndr_case_id=None)
            opt_out_fingerprint = compute_request_fingerprint(
                "opt_out", shipment.awb, None, canonical_payload
            )
            op, _ = await create_or_get_operation(
                session,
                tms_key_hash=tms_key_hash,
                shipment_id=shipment.id,
                awb=shipment.awb,
                ndr_case_id=conv.ndr_case_id,
                operation_type="opt_out",
                idempotency_key=opt_out_key,
                request_fingerprint=opt_out_fingerprint,
                sanitized_request_payload=sanitize_request_payload(
                    "opt_out", canonical_payload
                ),
                audit_metadata={"trigger": "stop_command"},
            )

            # Lock Shipment strictly AFTER tms_operations (global lock order)
            shipment_locked, _ = await get_tenant_shipment_for_conversation(
                session,
                tms_key_hash=tms_key_hash,
                conversation=conv,
                for_update=True,
            )
            assert shipment_locked is not None

            await upsert_customer_opt_out_suppression(
                session,
                tms_key_hash=tms_key_hash,
                customer_phone_hash=shipment_locked.customer_phone_hash,
                awb=shipment_locked.awb,
                tms_operation_id=op.id,
                opted_out_at=now,
            )

            shipment_locked.opted_out = True
            shipment_locked.updated_at = now

            confirm_key = f"stop-confirm:{conv.id}"
            confirm_lang = validated_language or conv.preferred_language
            existing_confirm = await get_message_by_idempotency_key(
                session,
                tms_key_hash=tms_key_hash,
                conversation_id=conv.id,
                idempotency_key=confirm_key,
            )
            confirm_plain_text: str | None = None
            if existing_confirm is None and conv.workflow_stage != WorkflowStage.CLOSED_OPT_OUT.value:
                confirm_plain_text = _build_opt_out_confirmation(confirm_lang)
                encrypted_confirm = self._encrypt_message(
                    confirm_plain_text,
                    tms_key_hash=tms_key_hash,
                    conversation_id=conv.id,
                    sender_role=MessageSenderRole.SYSTEM.value,
                )
                # system role respects human_takeover (does not emit assistant reply or clear takeover)
                confirm_msg, confirm_created = await insert_message(
                    session,
                    tms_key_hash=tms_key_hash,
                    conversation_id=conv.id,
                    sender_role=MessageSenderRole.SYSTEM.value,
                    content=encrypted_confirm,
                    language=confirm_lang,
                    delivery_state=MessageDeliveryState.PERSISTED.value,
                    idempotency_key=confirm_key,
                )
            else:
                confirm_msg = existing_confirm
                confirm_created = False

            last_at = (
                confirm_msg.created_at
                if confirm_created and confirm_msg is not None
                else (inbound_msg.created_at if inbound_created else None)
            )
            last_preview = (
                build_safe_message_preview(confirm_plain_text)
                if confirm_created and confirm_plain_text is not None
                else (
                    build_safe_message_preview(validated_content)
                    if inbound_created
                    else None
                )
            )

            await apply_opt_out_closure_to_conversation(
                session,
                conv,
                now=now,
                active_tms_operation_id=op.id,
                last_message_at=last_at,
                last_message_preview=last_preview,
            )

            op_id = op.id
            op_awb = op.awb
            op_idem_key = op.idempotency_key
            inbound_rec = self._to_decrypted_message_record(
                inbound_msg, tms_key_hash=tms_key_hash
            )
            confirm_rec = (
                self._to_decrypted_message_record(
                    confirm_msg, tms_key_hash=tms_key_hash
                )
                if confirm_msg is not None
                else None
            )

            # COMMIT Tx_STOP BEFORE ANY EXTERNAL TMS HTTP REQUEST
            await session.commit()
            logger.info(
                "Committed Tx_STOP conv_id=%s op_id=%s tenant=%s confirm_created=%s",
                conv.id,
                op_id,
                tms_key_hash[:8],
                confirm_created,
            )
        except Exception:
            await session.rollback()
            raise

        # Post-commit external TMS dispatch outside DB locks; failures NEVER roll back local STOP
        if dispatch_tms and tms_client is not None and tenant is not None:
            rec_svc = recovery_service or RecoveryService(now_fn=self._now_fn)
            try:
                claimed = await claim_pending_operation(
                    session,
                    tms_key_hash=tms_key_hash,
                    operation_id=op_id,
                    now=self._now_fn(),
                )
                await session.commit()
                if claimed is not None:
                    tms_result = await tms_client.register_opt_out(
                        op_awb,
                        idempotency_key=op_idem_key,
                        api_key=tenant.raw_api_key,
                        priority=RequestPriority.LIVE,
                    )
                    await rec_svc._persist_tms_outcome(
                        session,
                        tenant=tenant,
                        operation_id=claimed.id,
                        tms_result=tms_result,
                        tms_client=tms_client,
                        awb=op_awb,
                        priority=RequestPriority.LIVE,
                    )
                    await session.commit()
            except Exception:
                await session.rollback()
                logger.warning(
                    "Post-Tx_STOP TMS dispatch deferred for op_id=%s tenant=%s; local suppression remains active",
                    op_id,
                    tms_key_hash[:8],
                )

        return InboundCustomerMessageResult(
            message=inbound_rec,
            confirmation_message=confirm_rec,
            confirmation_created=confirm_created,
            message_created=inbound_created,
            is_stop=True,
            suppressed=True,
            llm_allowed=False,
            opt_out_operation_id=op_id,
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
            record = self._to_decrypted_message_record(
                updated, tms_key_hash=tms_key_hash
            )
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
        return [
            self._to_decrypted_message_record(r, tms_key_hash=tms_key_hash)
            for r in rows
        ]

    async def list_messages_page(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[ConversationMessageRecord], int]:
        """List bounded chronological messages plus total count (never includes notes)."""
        if limit < 1 or limit > 200:
            raise ConversationValidationError("limit must be between 1 and 200")
        if offset < 0:
            raise ConversationValidationError("offset must be >= 0")

        conv = await get_conversation_by_id(
            session,
            tms_key_hash=tms_key_hash,
            conversation_id=conversation_id,
        )
        if conv is None:
            raise ConversationNotFoundError("Conversation not found for tenant")

        total = await count_messages_for_conversation(
            session,
            tms_key_hash=tms_key_hash,
            conversation_id=conv.id,
        )
        rows = await list_messages_chronological(
            session,
            tms_key_hash=tms_key_hash,
            conversation_id=conv.id,
            limit=limit,
            offset=offset,
        )
        return [
            self._to_decrypted_message_record(r, tms_key_hash=tms_key_hash)
            for r in rows
        ], total

    async def issue_customer_session_token(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
        ttl_seconds: int = 86400,
    ) -> tuple[str, datetime]:
        """Generate and store SHA-256 hash of a short-lived customer access token."""
        if ttl_seconds < 300 or ttl_seconds > 259200:
            raise ConversationValidationError(
                "ttl_seconds must be between 300 and 259200 (72 hours)"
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
            if conv.status == ConversationStatus.RESOLVED.value or conv.workflow_stage in (
                WorkflowStage.CLOSED_OPT_OUT.value,
                WorkflowStage.CLOSED_POLITE.value,
            ):
                raise InvalidConversationTransitionError(
                    "Cannot issue a customer token for a closed or opted-out conversation"
                )
            now = self._now_fn()
            if now.tzinfo is None:
                now = now.replace(tzinfo=timezone.utc)
            expires_at = now + timedelta(seconds=ttl_seconds)
            raw_token, token_hash = generate_customer_access_token()
            conv.customer_token_hash = token_hash
            conv.customer_token_expires_at = expires_at
            conv.updated_at = now
            await session.flush()
            await session.commit()
            return raw_token, expires_at
        except Exception:
            await session.rollback()
            raise

    async def revoke_customer_session_token(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
    ) -> None:
        """Immediately revoke any active customer session token for a conversation."""
        try:
            conv = await get_conversation_by_id(
                session,
                tms_key_hash=tms_key_hash,
                conversation_id=conversation_id,
                for_update=True,
            )
            if conv is None:
                raise ConversationNotFoundError("Conversation not found for tenant")
            now = self._now_fn()
            if now.tzinfo is None:
                now = now.replace(tzinfo=timezone.utc)
            conv.customer_token_hash = None
            conv.customer_token_expires_at = now
            conv.updated_at = now
            await session.flush()
            await session.commit()
        except Exception:
            await session.rollback()
            raise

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

    async def list_notes_page(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[ConversationNoteRecord], int]:
        """List bounded chronological internal notes plus total count."""
        if limit < 1 or limit > 200:
            raise ConversationValidationError("limit must be between 1 and 200")
        if offset < 0:
            raise ConversationValidationError("offset must be >= 0")

        conv = await get_conversation_by_id(
            session,
            tms_key_hash=tms_key_hash,
            conversation_id=conversation_id,
        )
        if conv is None:
            raise ConversationNotFoundError("Conversation not found for tenant")

        total = await count_notes_for_conversation(
            session,
            tms_key_hash=tms_key_hash,
            conversation_id=conv.id,
        )
        rows = await list_notes_chronological(
            session,
            tms_key_hash=tms_key_hash,
            conversation_id=conv.id,
            limit=limit,
            offset=offset,
        )
        return [to_note_record(r) for r in rows], total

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
            if target == ConversationStatus.RESOLVED:
                updated = await apply_resolution_cleanup_to_conversation(
                    session, conv, now=now
                )
            else:
                updated = await update_conversation_fields(
                    session,
                    conv,
                    status=target.value,
                    resolved_at=None,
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
            updated = await apply_takeover_to_conversation(
                session,
                conv,
                assigned_operator=cleaned_operator,
                now=now,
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
            conv.state_version = conv.state_version + 1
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

    # ------------------------------------------------------------------
    # Stage 5.2B Phase 3: Lease Management, Fencing & Confirmation Claims
    # ------------------------------------------------------------------

    async def acquire_processing_lease(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
        lease_id: UUID | None = None,
        ttl_seconds: float = DEFAULT_LEASE_TTL_SECONDS,
    ) -> ConversationLeaseRecord:
        """Acquire or reacquire an expired conversation lease with monotonic lease_generation."""
        if ttl_seconds <= 0:
            raise ConversationValidationError("ttl_seconds must be > 0")
        assigned_lease_id = lease_id or uuid4()
        now = self._now_fn()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        expires_at = now + timedelta(seconds=ttl_seconds)

        try:
            acquired = await acquire_conversation_lease(
                session,
                tms_key_hash=tms_key_hash,
                conversation_id=conversation_id,
                lease_id=assigned_lease_id,
                expires_at=expires_at,
                now=now,
            )
            if acquired is None:
                existing = await get_conversation_by_id(
                    session,
                    tms_key_hash=tms_key_hash,
                    conversation_id=conversation_id,
                )
                if existing is None:
                    raise ConversationNotFoundError("Conversation not found for tenant")
                if existing.status == ConversationStatus.RESOLVED.value:
                    raise InvalidConversationTransitionError(
                        "Cannot acquire a processing lease on a resolved conversation"
                    )
                if existing.human_takeover:
                    raise InvalidConversationTransitionError(
                        "Cannot acquire a processing lease while human takeover is active"
                    )
                if existing.workflow_stage in (
                    WorkflowStage.COMPLETED_RECOVERY.value,
                    WorkflowStage.CLOSED_OPT_OUT.value,
                    WorkflowStage.CLOSED_POLITE.value,
                ):
                    raise InvalidConversationTransitionError(
                        f"Cannot acquire a processing lease in terminal stage '{existing.workflow_stage}'"
                    )
                raise ConversationLeaseConflictError(
                    "Conversation is currently leased by another active worker"
                )

            rec = ConversationLeaseRecord(
                conversation_id=acquired.id,
                lease_id=assigned_lease_id,
                lease_generation=acquired.lease_generation,
                state_version=acquired.state_version,
                expires_at=acquired.processing_lease_expires_at or expires_at,
                workflow_stage=acquired.workflow_stage,
            )
            await session.commit()
            return rec
        except Exception:
            await session.rollback()
            raise

    async def renew_processing_lease(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
        lease_id: UUID,
        lease_generation: int,
        ttl_seconds: float = DEFAULT_LEASE_TTL_SECONDS,
    ) -> ConversationLeaseRecord:
        """Renew an active unexpired lease if (lease_id, lease_generation) still matches."""
        if ttl_seconds <= 0:
            raise ConversationValidationError("ttl_seconds must be > 0")
        now = self._now_fn()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        expires_at = now + timedelta(seconds=ttl_seconds)

        try:
            renewed = await renew_conversation_lease(
                session,
                tms_key_hash=tms_key_hash,
                conversation_id=conversation_id,
                lease_id=lease_id,
                lease_generation=lease_generation,
                expires_at=expires_at,
                now=now,
            )
            if renewed is None:
                raise StaleLeaseError(
                    "Cannot renew lease: lease expired, revoked, or superseded by a newer generation"
                )
            rec = ConversationLeaseRecord(
                conversation_id=renewed.id,
                lease_id=lease_id,
                lease_generation=renewed.lease_generation,
                state_version=renewed.state_version,
                expires_at=renewed.processing_lease_expires_at or expires_at,
                workflow_stage=renewed.workflow_stage,
            )
            await session.commit()
            return rec
        except Exception:
            await session.rollback()
            raise

    async def release_processing_lease(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
        lease_id: UUID,
        lease_generation: int,
    ) -> bool:
        """Release a conversation lease safely without clearing newer workers' ownership."""
        now = self._now_fn()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        try:
            released = await release_conversation_lease(
                session,
                tms_key_hash=tms_key_hash,
                conversation_id=conversation_id,
                lease_id=lease_id,
                lease_generation=lease_generation,
                now=now,
            )
            await session.commit()
            return released
        except Exception:
            await session.rollback()
            raise

    async def apply_fenced_state_update(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
        lease_id: UUID,
        lease_generation: int,
        updates: dict[str, object],
        expected_state_version: int | None = None,
    ) -> ConversationSummaryRecord:
        """Apply automated state updates guarded strictly by lease fencing token."""
        now = self._now_fn()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        try:
            updated = await fenced_update_conversation(
                session,
                tms_key_hash=tms_key_hash,
                conversation_id=conversation_id,
                lease_id=lease_id,
                lease_generation=lease_generation,
                updates=updates,
                expected_state_version=expected_state_version,
                now=now,
            )
            if updated is None:
                raise StaleLeaseError(
                    "Fenced conversation update rejected: lease expired, revoked, taken over, opted out, or version mismatch"
                )
            summary = to_conversation_summary(updated)
            await session.commit()
            return summary
        except Exception:
            await session.rollback()
            raise

    async def claim_pending_action_execution(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
        lease_id: UUID,
        lease_generation: int,
        confirmation: PendingActionConfirmationRequest,
        settings: Settings | None = None,
    ) -> ExecutionClaimRecord:
        """Atomically execute Tx2 (`awaiting_confirmation -> executing`).

        Strictly preserves global lock order:
            conversations -> tms_operations -> shipments
        and verifies ALL execution preconditions before authorizing any TMS write.
        """
        try:
            action_enum = PendingActionType(confirmation.action_type)
        except ValueError as exc:
            raise ConfirmationRejectedError(
                f"Unsupported pending action type: {confirmation.action_type}"
            ) from exc

        now = self._now_fn()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

        try:
            # 1. Lock Conversation first
            conv = await get_conversation_by_id(
                session,
                tms_key_hash=tms_key_hash,
                conversation_id=conversation_id,
                for_update=True,
            )
            if conv is None:
                raise ConversationNotFoundError("Conversation not found for tenant")

            lease_exp = conv.processing_lease_expires_at
            if lease_exp is not None and lease_exp.tzinfo is None:
                lease_exp = lease_exp.replace(tzinfo=timezone.utc)
            if (
                conv.processing_lease_id != lease_id
                or conv.lease_generation != lease_generation
                or lease_exp is None
                or lease_exp <= now
            ):
                raise StaleLeaseError(
                    "Execution claim rejected: worker lease is expired, revoked, or superseded"
                )

            if conv.status == ConversationStatus.RESOLVED.value:
                raise ConfirmationRejectedError("Conversation is already resolved")
            if conv.human_takeover:
                raise ConfirmationRejectedError(
                    "Execution blocked: human takeover is active"
                )
            if conv.workflow_stage == WorkflowStage.CLOSED_OPT_OUT.value:
                raise ConfirmationRejectedError(
                    "Execution blocked: customer has opted out"
                )
            if conv.workflow_stage != WorkflowStage.AWAITING_CONFIRMATION.value:
                raise ConfirmationRejectedError(
                    f"Confirmation rejected in workflow_stage='{conv.workflow_stage}'"
                )
            if conv.state_version != confirmation.expected_state_version:
                raise ConfirmationRejectedError(
                    "Confirmation rejected: conversation state_version changed"
                )
            if conv.pending_action_type != action_enum.value:
                raise ConfirmationRejectedError(
                    "Confirmation rejected: pending action type mismatch"
                )
            if conv.pending_action_version != confirmation.expected_action_version:
                raise ConfirmationRejectedError(
                    "Confirmation rejected: stale pending_action_version"
                )

            action_exp = conv.pending_action_expires_at
            if action_exp is not None and action_exp.tzinfo is None:
                action_exp = action_exp.replace(tzinfo=timezone.utc)
            if action_exp is None or action_exp <= now:
                raise ConfirmationRejectedError(
                    "Confirmation rejected: pending action has expired"
                )

            if not isinstance(conv.pending_action_payload, dict):
                raise ConfirmationRejectedError(
                    "Confirmation rejected: persisted pending action payload is missing"
                )
            persisted_payload = copy.deepcopy(dict(conv.pending_action_payload))
            submitted_payload = dict(confirmation.canonical_payload)

            try:
                persisted_json = _canonical_json(persisted_payload)
                submitted_json = _canonical_json(submitted_payload)
            except (TypeError, ValueError) as exc:
                raise ConfirmationRejectedError(
                    "Confirmation rejected: payload is not canonically serializable"
                ) from exc

            if not constant_time_equals(persisted_json, submitted_json):
                raise ConfirmationRejectedError(
                    "Confirmation rejected: submitted payload does not match persisted pending action payload"
                )

            recomputed_fp = compute_pending_action_fingerprint(
                action_enum.value,
                conv.awb,
                conv.ndr_case_id,
                persisted_payload,
            )
            if (
                not conv.pending_action_fingerprint
                or not constant_time_equals(
                    conv.pending_action_fingerprint, recomputed_fp
                )
                or not constant_time_equals(
                    conv.pending_action_fingerprint,
                    confirmation.expected_action_fingerprint,
                )
            ):
                raise ConfirmationRejectedError(
                    "Confirmation rejected: pending action fingerprint mismatch"
                )

            if conv.active_tms_operation_id is not None:
                linked_op = await get_operation_by_id(
                    session,
                    tms_key_hash=tms_key_hash,
                    operation_id=conv.active_tms_operation_id,
                )
                if (
                    linked_op is not None
                    and OperationStatus(linked_op.status)
                    not in TERMINAL_OPERATION_STATUSES
                ):
                    raise ConfirmationRejectedError(
                        "Execution blocked: an unfinished TMS operation is already linked to this conversation"
                    )

            # 2. Read Shipment UNLOCKED first (preserves global lock order before tms_operations)
            shipment_ro, _ = await get_tenant_shipment_for_conversation(
                session,
                tms_key_hash=tms_key_hash,
                conversation=conv,
                for_update=False,
            )
            if shipment_ro is None:
                raise ConversationNotFoundError("Shipment not found for conversation")
            if shipment_ro.awb != conv.awb:
                raise ConfirmationRejectedError(
                    "Execution blocked: shipment AWB does not match conversation"
                )
            if shipment_ro.opted_out or await is_customer_opted_out(
                session,
                tms_key_hash=tms_key_hash,
                customer_phone_hash=shipment_ro.customer_phone_hash,
            ):
                raise ConfirmationRejectedError(
                    "Execution blocked: customer has opted out"
                )
            if shipment_ro.delivery_status == "RTO_CONFIRMED":
                raise ConfirmationRejectedError(
                    "Execution blocked: shipment is already marked RTO_CONFIRMED"
                )
            if (
                action_enum == PendingActionType.PREPAID
                and shipment_ro.payment_mode != "COD"
            ):
                raise ConfirmationRejectedError(
                    "Execution blocked: only COD shipments can switch to prepaid"
                )

            # 3. Map action_type -> tms_operations.operation_type & validate DTO BEFORE claiming IN_PROGRESS
            tms_op_type = (
                "payment_mode"
                if action_enum == PendingActionType.PREPAID
                else action_enum.value
            )
            execution_payload = persisted_payload
            if action_enum == PendingActionType.ADDRESS:
                if persisted_payload.get("has_encrypted_draft") is not True:
                    raise ConfirmationRejectedError(
                        "Confirmation rejected: plaintext address payloads are forbidden; encrypted draft required"
                    )
                if not conv.pending_address_draft_ciphertext:
                    raise ConfirmationRejectedError(
                        "Confirmation rejected: encrypted address draft is missing"
                    )
                try:
                    decrypted_address = decrypt_address_draft(
                        conv.pending_address_draft_ciphertext,
                        tms_key_hash=tms_key_hash,
                        conversation_id=conv.id,
                        pending_action_version=conv.pending_action_version,
                        settings=settings or get_settings(),
                    )
                except AddressDraftEncryptionError as exc:
                    raise ConfirmationRejectedError(
                        "Confirmation rejected: encrypted address draft could not be decrypted or verified"
                    ) from exc
                if (
                    not constant_time_equals(
                        decrypted_address.city, str(persisted_payload.get("city", ""))
                    )
                    or not constant_time_equals(
                        decrypted_address.pincode,
                        str(persisted_payload.get("pincode", "")),
                    )
                ):
                    raise ConfirmationRejectedError(
                        "Confirmation rejected: decrypted address draft metadata mismatch"
                    )
                execution_payload = decrypted_address.model_dump()

            _validate_tms_payload_for_action(tms_op_type, execution_payload)

            logical_id = (
                confirmation.logical_id
                or f"conv:{conv.id}:v{conv.pending_action_version}"
            )
            idem_key = (
                confirmation.idempotency_key.strip()
                if confirmation.idempotency_key and confirmation.idempotency_key.strip()
                else generate_idempotency_key(
                    tms_op_type,
                    shipment_ro.awb,
                    logical_id,
                    execution_payload,
                )
            )
            fingerprint = recomputed_fp
            sanitized_req = sanitize_request_payload(tms_op_type, execution_payload)

            # Lock tms_operations BEFORE shipments (global lock order)
            op, created_new = await create_or_get_operation(
                session,
                tms_key_hash=tms_key_hash,
                shipment_id=shipment_ro.id,
                awb=shipment_ro.awb,
                ndr_case_id=conv.ndr_case_id,
                operation_type=tms_op_type,
                idempotency_key=idem_key,
                request_fingerprint=fingerprint,
                sanitized_request_payload=sanitized_req,
                audit_metadata={
                    "conversation_id": str(conv.id),
                    "pending_action_version": conv.pending_action_version,
                    "lease_generation": lease_generation,
                },
            )
            if not created_new and op.status != OperationStatus.PENDING.value:
                raise ConfirmationRejectedError(
                    "Confirmation rejected: matching TMS operation was already claimed or executed"
                )

            claimed_op = await claim_pending_operation(
                session,
                tms_key_hash=tms_key_hash,
                operation_id=op.id,
                now=now,
            )
            if claimed_op is None:
                raise ConfirmationRejectedError(
                    "Confirmation rejected: operation already claimed concurrently"
                )

            # 4. Lock Shipment strictly AFTER tms_operations and re-verify eligibility
            shipment_locked, _ = await get_tenant_shipment_for_conversation(
                session,
                tms_key_hash=tms_key_hash,
                conversation=conv,
                for_update=True,
            )
            if shipment_locked is None:
                raise ConversationNotFoundError("Shipment not found for conversation")
            if shipment_locked.opted_out:
                raise ConfirmationRejectedError(
                    "Execution blocked: customer opted out concurrently"
                )
            if shipment_locked.delivery_status == "RTO_CONFIRMED":
                raise ConfirmationRejectedError(
                    "Execution blocked: shipment is already marked RTO_CONFIRMED"
                )
            if (
                action_enum == PendingActionType.PREPAID
                and shipment_locked.payment_mode != "COD"
            ):
                raise ConfirmationRejectedError(
                    "Execution blocked: only COD shipments can switch to prepaid"
                )

            # 5. Atomic workflow transition awaiting_confirmation -> executing
            assert_valid_workflow_stage_transition(
                WorkflowStage(conv.workflow_stage),
                WorkflowStage.EXECUTING,
            )
            conv.workflow_stage = WorkflowStage.EXECUTING.value
            conv.active_tms_operation_id = claimed_op.id
            conv.pending_action_type = None
            conv.pending_action_fingerprint = None
            conv.pending_action_payload = None
            conv.pending_action_expires_at = None
            conv.pending_action_version = conv.pending_action_version + 1
            conv.state_version = conv.state_version + 1
            conv.updated_at = now
            await session.flush()
            await session.refresh(conv)

            claim = ExecutionClaimRecord(
                conversation_id=conv.id,
                lease_generation=conv.lease_generation,
                state_version=conv.state_version,
                operation_id=claimed_op.id,
                idempotency_key=claimed_op.idempotency_key,
                operation_type=claimed_op.operation_type,
                awb=claimed_op.awb,
                canonical_payload=execution_payload,
            )
            await session.commit()
            return claim
        except Exception:
            await session.rollback()
            raise

    @staticmethod
    def _invoke_tms_for_claim(
        *,
        tms_client: DelliveryTMSClient,
        tenant: TenantContext,
        claim: ExecutionClaimRecord,
        canonical_payload: dict[str, object],
    ) -> Awaitable[TMSOperationResult]:
        if claim.operation_type == "reattempt":
            return tms_client.schedule_reattempt(
                claim.awb,
                ReattemptRequest.model_validate(canonical_payload),
                idempotency_key=claim.idempotency_key,
                api_key=tenant.raw_api_key,
                priority=RequestPriority.LIVE,
            )
        if claim.operation_type == "address":
            return tms_client.update_address(
                claim.awb,
                AddressUpdateRequest.model_validate(canonical_payload),
                idempotency_key=claim.idempotency_key,
                api_key=tenant.raw_api_key,
                priority=RequestPriority.LIVE,
            )
        if claim.operation_type == "payment_mode":
            return tms_client.switch_to_prepaid(
                claim.awb,
                idempotency_key=claim.idempotency_key,
                api_key=tenant.raw_api_key,
                priority=RequestPriority.LIVE,
            )
        if claim.operation_type == "rto":
            return tms_client.confirm_rto(
                claim.awb,
                RtoRequest.model_validate(canonical_payload),
                idempotency_key=claim.idempotency_key,
                api_key=tenant.raw_api_key,
                priority=RequestPriority.LIVE,
            )
        raise ConfirmationRejectedError(
            f"Unsupported execution claim operation_type: {claim.operation_type}"
        )

    async def execute_confirmed_pending_action(
        self,
        session: AsyncSession,
        *,
        tenant: TenantContext,
        conversation_id: UUID,
        lease_id: UUID,
        lease_generation: int,
        confirmation: PendingActionConfirmationRequest,
        tms_client: DelliveryTMSClient | None = None,
        tms_call: Callable[[ExecutionClaimRecord], Awaitable[TMSOperationResult]] | None = None,
        recovery_service: RecoveryService | None = None,
        release_lease: bool = True,
        settings: Settings | None = None,
    ) -> ConfirmedExecutionResult:
        """Execute a confirmed pending recovery action with pre- and post-dispatch fencing.

        1. Runs atomic Tx2 (`claim_pending_action_execution`). Any lease theft, takeover,
           STOP, expiry, or mismatch aborts here with ZERO TMS HTTP calls.
        2. Dispatches external TMS call strictly OUTSIDE any database transaction.
        3. Once dispatched, losing the conversation lease NEVER cancels the HTTP call
           or marks the TmsOperation cancelled: persists the outcome independently on
           `tms_operations` via RecoveryService._persist_tms_outcome().
        4. Runs fenced Tx3 on `conversations` checking `(lease_id, lease_generation)`.
           If fenced (0 rows updated), returns `fenced=True` without overwriting
           takeover metadata, workflow state, or emitting automated replies.
        """
        if tms_call is None and tms_client is None:
            raise ConversationValidationError(
                "Either tms_client or tms_call must be supplied"
            )

        claim = await self.claim_pending_action_execution(
            session,
            tms_key_hash=tenant.tms_key_hash,
            conversation_id=conversation_id,
            lease_id=lease_id,
            lease_generation=lease_generation,
            confirmation=confirmation,
            settings=settings,
        )

        rec_svc = recovery_service or RecoveryService()
        fenced = False
        conversation_updated = False
        op_status = OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value
        recon_outcome: str | None = "UNCONFIRMED"
        payment_link: str | None = None
        result_error_code: str | None = None

        try:
            # Stage 1: External TMS call strictly outside any open DB lock/transaction.
            # Any unexpected Exception after Tx2 is treated as an uncertain external
            # outcome (UNKNOWN_PENDING_RECONCILIATION, suppress_auto_replay=True).
            try:
                if tms_call is not None:
                    tms_result = await tms_call(claim)
                else:
                    assert tms_client is not None
                    tms_result = await self._invoke_tms_for_claim(
                        tms_client=tms_client,
                        tenant=tenant,
                        claim=claim,
                        canonical_payload=dict(claim.canonical_payload),
                    )
            except Exception as exc:
                result_error_code = "DISPATCH_EXCEPTION"
                err_now = self._now_fn()
                if err_now.tzinfo is None:
                    err_now = err_now.replace(tzinfo=timezone.utc)
                await session.rollback()
                await finalize_operation(
                    session,
                    tms_key_hash=tenant.tms_key_hash,
                    operation_id=claim.operation_id,
                    target_status=OperationStatus.UNKNOWN_PENDING_RECONCILIATION,
                    error_code=result_error_code,
                    error_message=(
                        f"Unexpected error during TMS dispatch ({type(exc).__name__})"
                    ),
                    reconciliation_outcome="UNCONFIRMED",
                    mark_reconciled=False,
                    next_retry_at=rec_svc._next_retry_at(1, err_now),
                    audit_metadata_updates={
                        "dispatch_exception": type(exc).__name__,
                        "suppress_auto_replay": True,
                    },
                    now=err_now,
                )
                await session.commit()
                logger.warning(
                    "Unexpected exception during TMS dispatch conv_id=%s op_id=%s exc=%s",
                    conversation_id,
                    claim.operation_id,
                    type(exc).__name__,
                )
                tx3_updates: dict[str, object] = {
                    "workflow_stage": WorkflowStage.AWAITING_RECONCILIATION.value,
                    "handoff_reason": "tms_dispatch_exception",
                }
            else:
                # Stage 2: Persist authoritative TMS outcome independently of lease.
                # If persistence fails after TMS responded, never claim success/failure:
                # roll back and mark UNKNOWN_PENDING_RECONCILIATION with suppress_auto_replay.
                try:
                    final_op = await rec_svc._persist_tms_outcome(
                        session,
                        tenant=tenant,
                        operation_id=claim.operation_id,
                        tms_result=tms_result,
                        tms_client=tms_client,
                        awb=claim.awb,
                        priority=RequestPriority.LIVE,
                    )
                    op_status = final_op.status
                    recon_outcome = final_op.reconciliation_outcome
                    result_error_code = final_op.last_error_code
                    if isinstance(final_op.response_payload, dict):
                        raw_link = final_op.response_payload.get("payment_link")
                        if isinstance(raw_link, str) and raw_link:
                            payment_link = raw_link
                    await session.commit()
                except Exception as exc:
                    result_error_code = "POST_DISPATCH_PERSIST_ERROR"
                    op_status = OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value
                    recon_outcome = "UNCONFIRMED"
                    payment_link = None
                    err_now = self._now_fn()
                    if err_now.tzinfo is None:
                        err_now = err_now.replace(tzinfo=timezone.utc)
                    await session.rollback()
                    await finalize_operation(
                        session,
                        tms_key_hash=tenant.tms_key_hash,
                        operation_id=claim.operation_id,
                        target_status=OperationStatus.UNKNOWN_PENDING_RECONCILIATION,
                        error_code=result_error_code,
                        error_message=(
                            f"Unexpected error persisting TMS outcome ({type(exc).__name__})"
                        ),
                        reconciliation_outcome="UNCONFIRMED",
                        mark_reconciled=False,
                        next_retry_at=rec_svc._next_retry_at(1, err_now),
                        audit_metadata_updates={
                            "persist_exception": type(exc).__name__,
                            "suppress_auto_replay": True,
                        },
                        now=err_now,
                    )
                    await session.commit()
                    logger.warning(
                        "Post-dispatch persistence failed conv_id=%s op_id=%s exc=%s",
                        conversation_id,
                        claim.operation_id,
                        type(exc).__name__,
                    )
                    tx3_updates = {
                        "workflow_stage": WorkflowStage.AWAITING_RECONCILIATION.value,
                        "handoff_reason": "tms_persistence_error",
                    }
                else:
                    if op_status == OperationStatus.SUCCEEDED.value:
                        tx3_updates = {
                            "workflow_stage": WorkflowStage.COMPLETED_RECOVERY.value,
                            "pending_address_draft_ciphertext": None,
                        }
                    elif op_status == OperationStatus.FAILED.value:
                        tx3_updates = {
                            "workflow_stage": WorkflowStage.ESCALATED.value,
                            "pending_address_draft_ciphertext": None,
                            "handoff_reason": result_error_code or "tms_confirmed_failure",
                        }
                    else:
                        tx3_updates = {
                            "workflow_stage": WorkflowStage.AWAITING_RECONCILIATION.value,
                            "handoff_reason": "tms_outcome_unknown",
                        }

            # Stage 3: Fenced Tx3 updates Conversation ONLY if lease_id & lease_generation match.
            # Failures here must NOT overwrite the already-committed TmsOperation status.
            tx3_now = self._now_fn()
            if tx3_now.tzinfo is None:
                tx3_now = tx3_now.replace(tzinfo=timezone.utc)

            updated_conv = await fenced_update_conversation(
                session,
                tms_key_hash=tenant.tms_key_hash,
                conversation_id=conversation_id,
                lease_id=lease_id,
                lease_generation=claim.lease_generation,
                updates=tx3_updates,
                now=tx3_now,
                require_unexpired=True,
                increment_state_version=True,
                allow_terminal_stage=True,
            )
            await session.commit()
            if updated_conv is None:
                fenced = True
                logger.info(
                    "Post-dispatch Tx3 fenced conv_id=%s op_id=%s gen=%s op_status=%s",
                    conversation_id,
                    claim.operation_id,
                    claim.lease_generation,
                    op_status,
                )
            else:
                conversation_updated = True

            return ConfirmedExecutionResult(
                operation_id=claim.operation_id,
                operation_status=op_status,
                idempotency_key=claim.idempotency_key,
                fenced=fenced,
                conversation_updated=conversation_updated,
                reconciliation_outcome=recon_outcome,
                payment_link=payment_link,
                error_code=result_error_code,
            )
        except Exception:
            await session.rollback()
            raise
        finally:
            if release_lease:
                try:
                    now_rel = self._now_fn()
                    if now_rel.tzinfo is None:
                        now_rel = now_rel.replace(tzinfo=timezone.utc)
                    await release_conversation_lease(
                        session,
                        tms_key_hash=tenant.tms_key_hash,
                        conversation_id=conversation_id,
                        lease_id=lease_id,
                        lease_generation=claim.lease_generation,
                        now=now_rel,
                    )
                    await session.commit()
                except Exception:
                    await session.rollback()
