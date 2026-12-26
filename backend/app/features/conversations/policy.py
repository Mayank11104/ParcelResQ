"""Deterministic policy engine gating LLM intents before confirmation preparation.

Core invariant:
    The LLM extracts structured intent only. It NEVER authorizes, selects, or
    executes any TMS mutation. Every proposed action is re-validated against
    authoritative database state, existing `recovery.rules`, live TMS pincode
    serviceability, opt-out suppression, operator takeover, and explicit
    customer confirmation requirements.
"""

from collections.abc import Callable
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.features.conversations.intent import (
    IntentName,
    StructuredIntentOutput,
)
from app.features.conversations.models import Conversation
from app.features.conversations.pii import AddressCandidate
from app.features.conversations.state_machine import (
    ConversationLanguage,
    ConversationStatus,
    PendingActionType,
    WorkflowStage,
)
from app.features.ndr.models import Shipment
from app.features.recovery.rules import (
    RecoveryRuleError,
    validate_address_fields,
    validate_no_prohibited_promises,
    validate_not_opted_out,
    validate_pincode_serviceable,
    validate_prepaid_eligible,
    validate_reattempt_rules,
    validate_rto_rules,
    validate_shipment_not_terminal_rto,
)
from app.integrations.dellivery_tms import (
    AddressUpdateRequest,
    DelliveryTMSClient,
    DelliveryTMSError,
)

PolicyOutcome = Literal[
    "prepare_confirmation",
    "collect_details",
    "reply_only",
    "escalate",
    "suppressed",
]


class PolicyDecision(BaseModel):
    """Deterministic authorization verdict produced without mutating TMS."""

    model_config = ConfigDict(extra="forbid")

    outcome: PolicyOutcome
    target_stage: WorkflowStage
    action_type: PendingActionType | None = None
    # Non-PII normalized slots ONLY (never raw address line1 or landmark)
    pending_action_payload: dict[str, object] | None = None
    # Validated address kept strictly in memory to be AES-256-GCM encrypted
    address_draft_to_encrypt: AddressUpdateRequest | None = None
    response_text: str
    missing_fields: list[str] = Field(default_factory=list)
    handoff_reason: str | None = None
    error_code: str | None = None


def _safe_response(
    candidate: str | None, fallback: str
) -> str:
    if not candidate:
        return fallback
    try:
        validate_no_prohibited_promises(candidate)
        return candidate[:400]
    except RecoveryRuleError:
        return fallback


def _clarification_or_escalate(
    *,
    clarification_count: int,
    max_clarifications: int,
    prompt_text: str,
    missing_fields: list[str],
    escalation_reason: str,
    language: ConversationLanguage,
) -> PolicyDecision:
    if clarification_count + 1 > max_clarifications:
        handoff_copy = {
            ConversationLanguage.EN: "I am connecting you with a delivery support specialist so we can resolve this accurately.",
            ConversationLanguage.HI: "आपकी सहायता के लिए मैं आपको हमारे डिलीवरी सपोर्ट विशेषज्ञ से जोड़ रहा हूँ।",
            ConversationLanguage.HINGLISH: "Aapki sahi help ke liye main aapko hamari support team se connect kar raha hoon.",
            ConversationLanguage.TA: "இதை சரியாக தீர்க்க உங்களை எங்கள் சப்போர்ட் குழுவினருடன் இணைக்கிறேன்.",
        }
        return PolicyDecision(
            outcome="escalate",
            target_stage=WorkflowStage.ESCALATED,
            response_text=handoff_copy[language],
            missing_fields=missing_fields,
            handoff_reason=escalation_reason[:120],
        )
    return PolicyDecision(
        outcome="collect_details",
        target_stage=WorkflowStage.COLLECTING_DETAILS,
        response_text=prompt_text[:400],
        missing_fields=missing_fields,
    )


class DeterministicPolicyEngine:
    """Evaluates LLM intent proposals strictly against authoritative ParcelResQ rules."""

    def __init__(
        self,
        *,
        min_confidence: float = 0.70,
        max_clarifications: int = 2,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._min_confidence = min_confidence
        self._max_clarifications = max_clarifications
        self._now_fn = now_fn

    async def evaluate(
        self,
        *,
        conversation: Conversation,
        shipment: Shipment,
        is_globally_opted_out: bool,
        intent_output: StructuredIntentOutput,
        address_candidate: AddressCandidate | None = None,
        tms_client: DelliveryTMSClient | None = None,
        tms_api_key: str | None = None,
        injection_signals: list[str] | None = None,
    ) -> PolicyDecision:
        """Return a deterministic policy decision; never performs TMS write mutations."""
        lang = intent_output.language

        # 1. Hard suppression, resolution, and human takeover gates
        if (
            conversation.workflow_stage == WorkflowStage.CLOSED_OPT_OUT.value
            or shipment.opted_out
            or is_globally_opted_out
        ):
            return PolicyDecision(
                outcome="suppressed",
                target_stage=WorkflowStage.CLOSED_OPT_OUT,
                response_text="",
                handoff_reason="customer_opted_out",
            )
        if (
            conversation.status == ConversationStatus.RESOLVED.value
            or conversation.workflow_stage
            in (
                WorkflowStage.COMPLETED_RECOVERY.value,
                WorkflowStage.CLOSED_POLITE.value,
            )
        ):
            return PolicyDecision(
                outcome="suppressed",
                target_stage=WorkflowStage(conversation.workflow_stage),
                response_text="",
                handoff_reason="conversation_closed",
            )
        if conversation.human_takeover:
            return PolicyDecision(
                outcome="suppressed",
                target_stage=WorkflowStage(conversation.workflow_stage),
                response_text="",
                handoff_reason="human_takeover_active",
            )
        if conversation.workflow_stage in (
            WorkflowStage.EXECUTING.value,
            WorkflowStage.AWAITING_RECONCILIATION.value,
        ):
            return PolicyDecision(
                outcome="reply_only",
                target_stage=WorkflowStage(conversation.workflow_stage),
                response_text=(
                    "Your previous request is still being checked with the courier. "
                    "We will update you once it is confirmed."
                ),
                handoff_reason="operation_in_flight",
            )

        # 2. Explicit customer escalation always honored safely
        if intent_output.intent == IntentName.HUMAN_AGENT_REQUEST:
            return PolicyDecision(
                outcome="escalate",
                target_stage=WorkflowStage.ESCALATED,
                response_text=_safe_response(
                    intent_output.response_suggestion,
                    "I am connecting you with a member of our delivery support team.",
                ),
                handoff_reason="customer_requested_human",
            )

        # 3. Prompt-injection signals escalate mutating/unknown turns instead of acting
        if injection_signals and intent_output.intent in (
            IntentName.UNKNOWN,
            IntentName.DELIVERY_RESCHEDULE,
            IntentName.ADDRESS_CORRECTION,
            IntentName.COD_TO_PREPAID,
            IntentName.CUSTOMER_REFUSAL,
        ):
            return PolicyDecision(
                outcome="escalate",
                target_stage=WorkflowStage.ESCALATED,
                response_text=(
                    "I can only help with rescheduling, updating your address, prepaid payment, "
                    "or connecting you to support. Sharing this with our team now."
                ),
                handoff_reason="prompt_injection_suspected",
                error_code="PROMPT_INJECTION_BLOCKED",
            )

        # 4. Read-only status question (never mutates TMS; minimal masked context only)
        if intent_output.intent == IntentName.DELIVERY_STATUS_QUESTION:
            next_slot = (
                f" Next scheduled attempt: {shipment.next_attempt_date}"
                f" ({shipment.next_attempt_slot})."
                if shipment.next_attempt_date and shipment.next_attempt_slot
                else ""
            )
            return PolicyDecision(
                outcome="reply_only",
                target_stage=WorkflowStage(conversation.workflow_stage),
                response_text=(
                    f"Your parcel status is currently {shipment.delivery_status}.{next_slot} "
                    "Would you like to reschedule delivery, update the address, or switch to prepaid?"
                ),
            )

        # 5. Low-confidence or unknown intent -> bounded clarification then escalate
        if (
            intent_output.intent == IntentName.UNKNOWN
            or intent_output.confidence < self._min_confidence
        ):
            return _clarification_or_escalate(
                clarification_count=conversation.clarification_count,
                max_clarifications=self._max_clarifications,
                prompt_text=(
                    "Could you please share whether you would like to reschedule delivery, "
                    "update your delivery address, switch Cash on Delivery to prepaid, or speak with support?"
                ),
                missing_fields=[],
                escalation_reason=intent_output.reason_for_escalation
                or "low_confidence_or_unknown",
                language=lang,
            )

        # 6. Hard opt-out & RTO eligibility check for all action intents
        try:
            validate_not_opted_out(shipment, is_globally_opted_out=is_globally_opted_out)
            validate_shipment_not_terminal_rto(shipment)
        except RecoveryRuleError as exc:
            return PolicyDecision(
                outcome="escalate",
                target_stage=WorkflowStage.ESCALATED,
                response_text=(
                    "This shipment is no longer eligible for automated changes. "
                    "I am escalating your request to our support team."
                ),
                handoff_reason=exc.error_code.lower(),
                error_code=exc.error_code,
            )

        # 7. Action-specific deterministic validation (NEVER auto-executes!)
        if intent_output.intent == IntentName.DELIVERY_RESCHEDULE:
            req_date = intent_output.fields.requested_date
            req_slot = intent_output.fields.requested_slot
            missing: list[str] = []
            if not req_date:
                missing.append("requested_date")
            if not req_slot:
                missing.append("requested_slot")
            if missing:
                return _clarification_or_escalate(
                    clarification_count=conversation.clarification_count,
                    max_clarifications=self._max_clarifications,
                    prompt_text=(
                        "Please share your preferred delivery date (within the next 3 days, "
                        "excluding Sunday) and slot: morning, afternoon, or evening."
                    ),
                    missing_fields=missing,
                    escalation_reason="missing_reattempt_details",
                    language=lang,
                )
            assert req_date is not None and req_slot is not None
            try:
                target_date, normalized_slot = validate_reattempt_rules(
                    req_date,
                    req_slot,
                    intent_output.fields.reason or "",
                    now_fn=self._now_fn,
                )
            except RecoveryRuleError as exc:
                return _clarification_or_escalate(
                    clarification_count=conversation.clarification_count,
                    max_clarifications=self._max_clarifications,
                    prompt_text=f"{exc.message}. Please share another valid date and slot.",
                    missing_fields=["requested_date", "requested_slot"],
                    escalation_reason=exc.error_code.lower(),
                    language=lang,
                )
            return PolicyDecision(
                outcome="prepare_confirmation",
                target_stage=WorkflowStage.AWAITING_CONFIRMATION,
                action_type=PendingActionType.REATTEMPT,
                pending_action_payload={
                    "date": target_date.isoformat(),
                    "slot": normalized_slot,
                    "note": (intent_output.fields.reason or "Customer requested reschedule")[:120],
                },
                response_text=(
                    f"Please confirm: reschedule your delivery to {target_date.isoformat()} "
                    f"in the {normalized_slot} slot?"
                ),
            )

        if intent_output.intent == IntentName.ADDRESS_CORRECTION:
            cand = address_candidate or AddressCandidate()
            missing_addr: list[str] = []
            if not cand.line1:
                missing_addr.append("address_line1")
            if not cand.landmark:
                missing_addr.append("landmark")
            if not cand.pincode:
                missing_addr.append("pincode")
            if missing_addr:
                return _clarification_or_escalate(
                    clarification_count=conversation.clarification_count,
                    max_clarifications=self._max_clarifications,
                    prompt_text=(
                        "Please share your complete house/flat number and street address, "
                        "a nearby landmark, and your 6-digit pincode."
                    ),
                    missing_fields=missing_addr,
                    escalation_reason="missing_address_details",
                    language=lang,
                )
            assert cand.line1 is not None and cand.landmark is not None and cand.pincode is not None
            try:
                clean_line1, clean_landmark, resolved_city, clean_pincode = (
                    validate_address_fields(
                        line1=cand.line1,
                        landmark=cand.landmark,
                        pincode=cand.pincode,
                        city=cand.city,
                        fallback_city=shipment.address_city,
                    )
                )
            except RecoveryRuleError as exc:
                return _clarification_or_escalate(
                    clarification_count=conversation.clarification_count,
                    max_clarifications=self._max_clarifications,
                    prompt_text=f"{exc.message}. Please provide the complete address details.",
                    missing_fields=["address_line1", "landmark", "pincode"],
                    escalation_reason=exc.error_code.lower(),
                    language=lang,
                )

            # Live pincode serviceability validation via Dellivery TMS (never trusted from LLM)
            if tms_client is None or not tms_api_key:
                return PolicyDecision(
                    outcome="escalate",
                    target_stage=WorkflowStage.ESCALATED,
                    response_text=(
                        "We need to verify delivery serviceability for your pincode before "
                        "updating the address. Sharing this with our support team now."
                    ),
                    handoff_reason="pincode_verification_unavailable",
                    error_code="PINCODE_CHECK_UNAVAILABLE",
                )
            try:
                await validate_pincode_serviceable(
                    clean_pincode,
                    tms_client=tms_client,
                    api_key=tms_api_key,
                )
            except RecoveryRuleError as exc:
                return PolicyDecision(
                    outcome="escalate",
                    target_stage=WorkflowStage.ESCALATED,
                    response_text=f"{exc.message}. I am connecting you with support for alternatives.",
                    handoff_reason=exc.error_code.lower(),
                    error_code=exc.error_code,
                )
            except DelliveryTMSError:
                return PolicyDecision(
                    outcome="escalate",
                    target_stage=WorkflowStage.ESCALATED,
                    response_text=(
                        "Unable to verify pincode serviceability right now. "
                        "Sharing your request with our support team."
                    ),
                    handoff_reason="pincode_check_failed",
                    error_code="PINCODE_CHECK_FAILED",
                )

            draft = AddressUpdateRequest(
                line1=clean_line1,
                landmark=clean_landmark,
                city=resolved_city,
                pincode=clean_pincode,
            )
            # Non-PII summary only; plaintext draft is encrypted separately before DB write
            return PolicyDecision(
                outcome="prepare_confirmation",
                target_stage=WorkflowStage.AWAITING_CONFIRMATION,
                action_type=PendingActionType.ADDRESS,
                pending_action_payload={
                    "city": draft.city,
                    "pincode": draft.pincode,
                    "has_encrypted_draft": True,
                },
                address_draft_to_encrypt=draft,
                response_text=(
                    f"Pincode {draft.pincode} ({draft.city}) is serviceable. "
                    "Please confirm you want us to update your delivery address?"
                ),
            )

        if intent_output.intent == IntentName.COD_TO_PREPAID:
            try:
                validate_prepaid_eligible(shipment)
            except RecoveryRuleError as exc:
                return PolicyDecision(
                    outcome="escalate",
                    target_stage=WorkflowStage.ESCALATED,
                    response_text=(
                        "This shipment is not eligible to switch to prepaid online. "
                        "Connecting you with our support team."
                    ),
                    handoff_reason=exc.error_code.lower(),
                    error_code=exc.error_code,
                )
            return PolicyDecision(
                outcome="prepare_confirmation",
                target_stage=WorkflowStage.AWAITING_CONFIRMATION,
                action_type=PendingActionType.PREPAID,
                pending_action_payload={"mode": "prepaid"},
                response_text=(
                    "Please confirm: switch this Cash on Delivery parcel to prepaid "
                    "so we can request a secure payment link?"
                ),
            )

        if intent_output.intent == IntentName.CUSTOMER_REFUSAL:
            reason = intent_output.fields.reason
            if not reason:
                return _clarification_or_escalate(
                    clarification_count=conversation.clarification_count,
                    max_clarifications=self._max_clarifications,
                    prompt_text=(
                        "To process a return-to-origin request, please confirm the reason "
                        "for refusing this delivery."
                    ),
                    missing_fields=["reason"],
                    escalation_reason="missing_rto_reason",
                    language=lang,
                )
            try:
                clean_reason = validate_rto_rules(shipment, reason)
            except RecoveryRuleError as exc:
                return PolicyDecision(
                    outcome="escalate",
                    target_stage=WorkflowStage.ESCALATED,
                    response_text=(
                        "I am sharing your cancellation request with our support team "
                        "to handle it accurately."
                    ),
                    handoff_reason=exc.error_code.lower(),
                    error_code=exc.error_code,
                )
            return PolicyDecision(
                outcome="prepare_confirmation",
                target_stage=WorkflowStage.AWAITING_CONFIRMATION,
                action_type=PendingActionType.RTO,
                pending_action_payload={"reason": clean_reason[:160]},
                response_text=(
                    "Please confirm: cancel this delivery and return the parcel to the sender?"
                ),
            )

        return PolicyDecision(
            outcome="escalate",
            target_stage=WorkflowStage.ESCALATED,
            response_text="I am sharing your request with our support team to assist you.",
            handoff_reason="unhandled_intent",
        )
