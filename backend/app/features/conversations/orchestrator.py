"""Stage 5.2B Phase 4 secure AI orchestration pipeline.

Coordinates inbound customer message handling strictly inside safe boundaries:
1. Acquire conversation processing lease (`LeaseHeartbeat` optional/supported).
2. Delegate `STOP` / opted-out suppression to `ConversationService` FIRST
   (bypasses PII scrubbing, Bedrock, and policy completely).
3. Persist inbound customer message under lease fencing (zero TOCTOU drop).
4. Scrub customer text across EN/HI/Hinglish/TA (`safe_for_llm` fail-closed gate).
5. Call `BedrockIntentExtractor` strictly outside any open DB transaction/lock,
   enforcing India residency gate & strict Pydantic output schema.
6. Run `DeterministicPolicyEngine` (reusing `recovery.rules` + live TMS pincode check).
7. Encrypt address drafts with dedicated `ADDRESS_DRAFT_ENCRYPTION_KEY` (AES-256-GCM
   with AAD binding) — ZERO raw address PII in `pending_action_payload`.
8. Persist state + canonical SHA-256 fingerprint via `fenced_update_conversation()`.
9. NEVER execute any TMS mutation directly from LLM output; customers must
   explicitly confirm through Phase 3 `Tx2`.
"""

from datetime import datetime, timedelta, timezone
import logging
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.features.conversations.crypto import (
    AddressDraftEncryptionError,
    build_non_pii_address_action_payload,
    encrypt_address_draft,
)
from app.features.conversations.exceptions import (
    ConversationNotFoundError,
    StaleLeaseError,
)
from app.features.conversations.intent import BedrockIntentExtractor
from app.features.conversations.leases import DEFAULT_LEASE_TTL_SECONDS
from app.features.conversations.message_crypto import encrypt_message_content
from app.features.conversations.models import Conversation
from app.features.conversations.pii import scrub_customer_text
from app.features.conversations.policy import DeterministicPolicyEngine, PolicyOutcome
from app.features.conversations.repository import (
    fenced_update_conversation,
    get_conversation_by_id,
    get_tenant_shipment_for_conversation,
    insert_message,
    release_conversation_lease,
    update_conversation_fields,
)
from app.features.conversations.service import (
    ConversationService,
    build_safe_message_preview,
    compute_pending_action_fingerprint,
)
from app.features.conversations.state_machine import (
    ConversationLanguage,
    ConversationStatus,
    MessageDeliveryState,
    MessageSenderRole,
    PendingActionType,
    WorkflowStage,
)
from app.features.recovery.repository import is_customer_opted_out
from app.integrations.dellivery_tms import DelliveryTMSClient
from app.shared.dependencies import TenantContext

logger = logging.getLogger(__name__)


class OrchestrationTurnResult(BaseModel):
    """Sanitized outcome of one orchestrated customer turn (never exposes raw PII)."""

    model_config = ConfigDict(extra="forbid")

    outcome: PolicyOutcome
    workflow_stage: str
    fenced: bool = False
    llm_invoked: bool = False
    is_stop: bool = False
    pending_action_type: str | None = None
    pending_action_version: int | None = None
    pending_action_fingerprint: str | None = None
    pending_action_expires_at: datetime | None = None
    state_version: int | None = None
    assistant_message_id: UUID | None = None
    response_text: str = ""
    handoff_reason: str | None = None
    fallback_reason: str | None = None
    redaction_counts: dict[str, int] = {}
    injection_signals: list[str] = []


class SecureConversationOrchestrator:
    """Orchestrates customer message -> scrub -> intent -> policy -> confirmation prep."""

    def __init__(
        self,
        *,
        settings: Settings,
        intent_extractor: BedrockIntentExtractor,
        policy_engine: DeterministicPolicyEngine | None = None,
        conversation_service: ConversationService | None = None,
    ) -> None:
        self._settings = settings
        self._intent_extractor = intent_extractor
        self._conversation_service = conversation_service or ConversationService()
        self._policy_engine = policy_engine or DeterministicPolicyEngine(
            min_confidence=settings.orchestration_min_confidence,
            max_clarifications=settings.orchestration_max_clarifications,
        )

    def _now(self) -> datetime:
        return datetime.now(timezone.utc)

    async def process_customer_turn(
        self,
        session: AsyncSession,
        *,
        tenant: TenantContext,
        conversation_id: UUID,
        content: str,
        language: str | None = None,
        idempotency_key: str | None = None,
        tms_client: DelliveryTMSClient | None = None,
        lease_ttl_seconds: float = DEFAULT_LEASE_TTL_SECONDS,
    ) -> OrchestrationTurnResult:
        """Process one untrusted customer turn without ever directly executing TMS writes."""
        # 1. STOP & existing opt-out suppression bypasses lease/PII/LLM completely
        inbound_res = await self._conversation_service.handle_inbound_customer_message(
            session,
            tms_key_hash=tenant.tms_key_hash,
            conversation_id=conversation_id,
            content=content,
            language=language,
            idempotency_key=idempotency_key,
            tms_client=tms_client,
            tenant=tenant,
        )
        if inbound_res.is_stop or inbound_res.suppressed:
            return OrchestrationTurnResult(
                outcome="suppressed",
                workflow_stage=WorkflowStage.CLOSED_OPT_OUT.value,
                llm_invoked=False,
                is_stop=inbound_res.is_stop,
                response_text=(
                    inbound_res.confirmation_message.content
                    if inbound_res.confirmation_message is not None
                    else ""
                ),
                handoff_reason="customer_opted_out",
            )
        if not inbound_res.llm_allowed:
            return OrchestrationTurnResult(
                outcome="suppressed",
                workflow_stage=WorkflowStage.ESCALATED.value,
                llm_invoked=False,
                handoff_reason="human_takeover_active",
            )
        # Duplicate idempotent submission: NEVER re-invoke Bedrock or duplicate pending actions
        if not inbound_res.message_created:
            return OrchestrationTurnResult(
                outcome="reply_only",
                workflow_stage=WorkflowStage.INITIAL.value,
                llm_invoked=False,
                handoff_reason="duplicate_message",
            )

        # 2. Acquire exclusive processing lease (fails cleanly if contended/taken over)
        lease = await self._conversation_service.acquire_processing_lease(
            session,
            tms_key_hash=tenant.tms_key_hash,
            conversation_id=conversation_id,
            ttl_seconds=lease_ttl_seconds,
        )
        try:
            # 3. Read authoritative context WITHOUT holding DB locks across external I/O
            conv = await get_conversation_by_id(
                session,
                tms_key_hash=tenant.tms_key_hash,
                conversation_id=conversation_id,
            )
            if conv is None:
                raise ConversationNotFoundError("Conversation not found for tenant")
            shipment, ndr_case = await get_tenant_shipment_for_conversation(
                session,
                tms_key_hash=tenant.tms_key_hash,
                conversation=conv,
            )
            if shipment is None:
                raise ConversationNotFoundError("Shipment not found for conversation")
            globally_opted_out = await is_customer_opted_out(
                session,
                tms_key_hash=tenant.tms_key_hash,
                customer_phone_hash=shipment.customer_phone_hash,
            )
            preferred_lang = ConversationLanguage(language or conv.preferred_language)
            shipment_summary = {
                "delivery_status": shipment.delivery_status,
                "payment_mode": shipment.payment_mode,
                "ndr_reason_code": ndr_case.reason_code if ndr_case else "",
                "attempt_no": str(ndr_case.attempt_no) if ndr_case else "",
                "courier_remark": ndr_case.courier_remark if ndr_case else "",
                "city": shipment.address_city,
            }
            conv_snapshot = conv
            ship_snapshot = shipment
            await session.commit()

            # 4. Multilingual PII detection & scrubbing (zero raw PII leaves this process!)
            scrubbed = scrub_customer_text(
                content,
                known_customer_name=ship_snapshot.customer_display_name,
                known_awb=ship_snapshot.awb,
                known_landmark=ship_snapshot.address_landmark,
                known_city=ship_snapshot.address_city,
            )

            # 5. Structured intent extraction (outside DB locks; residency- & schema-gated)
            intent_res = await self._intent_extractor.extract_intent(
                scrubbed=scrubbed,
                preferred_language=preferred_lang,
                shipment_summary=shipment_summary,
            )

            # 6. Deterministic policy evaluation (includes live pincode check if address)
            decision = await self._policy_engine.evaluate(
                conversation=conv_snapshot,
                shipment=ship_snapshot,
                is_globally_opted_out=globally_opted_out,
                intent_output=intent_res.intent_output,
                address_candidate=scrubbed.extracted_address,
                tms_client=tms_client,
                tms_api_key=tenant.raw_api_key,
                injection_signals=intent_res.injection_signals,
            )

            # 7. Re-lock & fenced commit; encrypt address draft strictly with dedicated key
            now = self._now()
            conv_locked = await get_conversation_by_id(
                session,
                tms_key_hash=tenant.tms_key_hash,
                conversation_id=conversation_id,
                for_update=True,
            )
            if conv_locked is None:
                await session.rollback()
                return OrchestrationTurnResult(
                    outcome="suppressed",
                    workflow_stage=WorkflowStage.ESCALATED.value,
                    fenced=True,
                    llm_invoked=intent_res.llm_invoked,
                    handoff_reason="conversation_missing",
                )

            lease_exp = conv_locked.processing_lease_expires_at
            if lease_exp is not None and lease_exp.tzinfo is None:
                lease_exp = lease_exp.replace(tzinfo=timezone.utc)
            locked_stage = conv_locked.workflow_stage
            if (
                conv_locked.processing_lease_id != lease.lease_id
                or conv_locked.lease_generation != lease.lease_generation
                or lease_exp is None
                or lease_exp <= now
                or conv_locked.human_takeover
                or locked_stage == WorkflowStage.CLOSED_OPT_OUT.value
                or conv_locked.status == ConversationStatus.RESOLVED.value
            ):
                await session.rollback()
                logger.info(
                    "Orchestration commit fenced conv_id=%s gen=%s",
                    conversation_id,
                    lease.lease_generation,
                )
                return OrchestrationTurnResult(
                    outcome="suppressed",
                    workflow_stage=locked_stage,
                    fenced=True,
                    llm_invoked=intent_res.llm_invoked,
                    handoff_reason="lease_lost_or_takeover",
                    redaction_counts=scrubbed.redaction_counts,
                    injection_signals=intent_res.injection_signals,
                )

            if decision.outcome == "suppressed":
                await session.rollback()
                return OrchestrationTurnResult(
                    outcome="suppressed",
                    workflow_stage=locked_stage,
                    llm_invoked=intent_res.llm_invoked,
                    handoff_reason=decision.handoff_reason,
                    redaction_counts=scrubbed.redaction_counts,
                    injection_signals=intent_res.injection_signals,
                )

            updates: dict[str, object] = {
                "workflow_stage": decision.target_stage.value,
            }
            next_action_ver: int | None = None
            action_fp: str | None = None
            action_exp: datetime | None = None

            if decision.outcome == "prepare_confirmation" and decision.action_type is not None:
                next_action_ver = conv_locked.pending_action_version + 1
                action_exp = now + timedelta(
                    seconds=self._settings.orchestration_pending_action_ttl_seconds
                )
                if decision.action_type == PendingActionType.ADDRESS:
                    if decision.address_draft_to_encrypt is None:
                        raise AddressDraftEncryptionError("Missing validated address draft")
                    # Fail closed if ADDRESS_DRAFT_ENCRYPTION_KEY missing/reused (zero plaintext fallback!)
                    ciphertext = encrypt_address_draft(
                        decision.address_draft_to_encrypt,
                        tms_key_hash=tenant.tms_key_hash,
                        conversation_id=conv_locked.id,
                        pending_action_version=next_action_ver,
                        settings=self._settings,
                    )
                    non_pii_payload = build_non_pii_address_action_payload(
                        decision.address_draft_to_encrypt
                    )
                    updates["pending_address_draft_ciphertext"] = ciphertext
                else:
                    non_pii_payload = dict(decision.pending_action_payload or {})
                    updates["pending_address_draft_ciphertext"] = None

                action_fp = compute_pending_action_fingerprint(
                    decision.action_type.value,
                    conv_locked.awb,
                    conv_locked.ndr_case_id,
                    non_pii_payload,
                )
                updates.update(
                    {
                        "pending_action_version": next_action_ver,
                        "pending_action_type": decision.action_type.value,
                        "pending_action_fingerprint": action_fp,
                        "pending_action_payload": non_pii_payload,
                        "pending_action_expires_at": action_exp,
                        "handoff_reason": None,
                    }
                )
            elif decision.outcome == "collect_details":
                updates["clarification_count"] = conv_locked.clarification_count + 1
                updates["pending_address_draft_ciphertext"] = None
                updates["pending_action_type"] = None
                updates["pending_action_fingerprint"] = None
                updates["pending_action_payload"] = None
                updates["pending_action_expires_at"] = None
            elif decision.outcome == "escalate":
                updates["handoff_reason"] = decision.handoff_reason
                updates["pending_address_draft_ciphertext"] = None
                updates["pending_action_type"] = None
                updates["pending_action_fingerprint"] = None
                updates["pending_action_payload"] = None
                updates["pending_action_expires_at"] = None
                updates["pending_action_version"] = conv_locked.pending_action_version + 1

            updated_conv = await fenced_update_conversation(
                session,
                tms_key_hash=tenant.tms_key_hash,
                conversation_id=conversation_id,
                lease_id=lease.lease_id,
                lease_generation=lease.lease_generation,
                updates=updates,
                now=now,
                require_unexpired=True,
                increment_state_version=True,
                allow_terminal_stage=True,
            )
            if updated_conv is None:
                await session.rollback()
                raise StaleLeaseError(
                    "Orchestration state update fenced due to concurrent lease change"
                )

            assistant_msg_id: UUID | None = None
            if decision.response_text:
                encrypted_reply = encrypt_message_content(
                    decision.response_text,
                    tms_key_hash=tenant.tms_key_hash,
                    conversation_id=conv_locked.id,
                    sender_role=MessageSenderRole.ASSISTANT.value,
                    settings=self._settings,
                )
                msg, _ = await insert_message(
                    session,
                    tms_key_hash=tenant.tms_key_hash,
                    conversation_id=conv_locked.id,
                    sender_role=MessageSenderRole.ASSISTANT.value,
                    content=encrypted_reply,
                    language=intent_res.intent_output.language.value,
                    delivery_state=MessageDeliveryState.PERSISTED.value,
                    idempotency_key=None,
                )
                assistant_msg_id = msg.id
                await update_conversation_fields(
                    session,
                    updated_conv,
                    last_message_at=msg.created_at,
                    last_message_preview=build_safe_message_preview(decision.response_text),
                    status=ConversationStatus.AWAITING_CUSTOMER.value,
                    updated_at=now,
                )

            state_ver = updated_conv.state_version
            wf_stage = updated_conv.workflow_stage
            await session.commit()

            return OrchestrationTurnResult(
                outcome=decision.outcome,
                workflow_stage=wf_stage,
                fenced=False,
                llm_invoked=intent_res.llm_invoked,
                pending_action_type=(
                    decision.action_type.value if decision.action_type else None
                ),
                pending_action_version=next_action_ver,
                pending_action_fingerprint=action_fp,
                pending_action_expires_at=action_exp,
                state_version=state_ver,
                assistant_message_id=assistant_msg_id,
                response_text=decision.response_text,
                handoff_reason=decision.handoff_reason,
                fallback_reason=intent_res.fallback_reason,
                redaction_counts=scrubbed.redaction_counts,
                injection_signals=intent_res.injection_signals,
            )
        except Exception:
            await session.rollback()
            raise
        finally:
            try:
                await release_conversation_lease(
                    session,
                    tms_key_hash=tenant.tms_key_hash,
                    conversation_id=conversation_id,
                    lease_id=lease.lease_id,
                    lease_generation=lease.lease_generation,
                    now=self._now(),
                )
                await session.commit()
            except Exception:
                await session.rollback()

    async def cancel_pending_action(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        conversation_id: UUID,
    ) -> Conversation:
        """Clear pending confirmation slots and encrypted address draft immediately."""
        now = self._now()
        try:
            conv = await get_conversation_by_id(
                session,
                tms_key_hash=tms_key_hash,
                conversation_id=conversation_id,
                for_update=True,
            )
            if conv is None:
                raise ConversationNotFoundError("Conversation not found for tenant")
            conv.pending_address_draft_ciphertext = None
            conv.pending_action_type = None
            conv.pending_action_fingerprint = None
            conv.pending_action_payload = None
            conv.pending_action_expires_at = None
            conv.pending_action_version = conv.pending_action_version + 1
            conv.state_version = conv.state_version + 1
            if conv.workflow_stage == WorkflowStage.AWAITING_CONFIRMATION.value:
                conv.workflow_stage = WorkflowStage.COLLECTING_DETAILS.value
            conv.updated_at = now
            await session.flush()
            await session.refresh(conv)
            await session.commit()
            return conv
        except Exception:
            await session.rollback()
            raise

    async def expire_stale_pending_actions(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str | None = None,
        now: datetime | None = None,
    ) -> int:
        """Scrub expired encrypted address drafts and pending confirmation slots."""
        effective_now = now or self._now()
        if effective_now.tzinfo is None:
            effective_now = effective_now.replace(tzinfo=timezone.utc)
        stmt = (
            update(Conversation)
            .where(
                Conversation.pending_action_expires_at.is_not(None),
                Conversation.pending_action_expires_at <= effective_now,
                Conversation.workflow_stage != WorkflowStage.EXECUTING.value,
            )
            .values(
                pending_address_draft_ciphertext=None,
                pending_action_type=None,
                pending_action_fingerprint=None,
                pending_action_payload=None,
                pending_action_expires_at=None,
                pending_action_version=Conversation.pending_action_version + 1,
                state_version=Conversation.state_version + 1,
                updated_at=effective_now,
            )
            .returning(Conversation.id)
        )
        if tms_key_hash is not None:
            stmt = stmt.where(Conversation.tms_key_hash == tms_key_hash)
        rows = list((await session.execute(stmt)).scalars().all())
        await session.commit()
        return len(rows)
