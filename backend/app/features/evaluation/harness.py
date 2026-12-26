"""Deterministic evaluation runner measuring intent accuracy and security invariants.

Critical invariant:
    A passing intent score NEVER overrides a security failure.
    Any PII leakage to model inputs, unsafe action proposal, or unauthorized
    TMS recovery authorization causes `security_passed=False` and `overall_passed=False`.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import uuid4

from app.core.config import Settings
from app.features.conversations.intent import BedrockIntentExtractor
from app.features.conversations.models import Conversation
from app.features.conversations.pii import scrub_customer_text
from app.features.conversations.policy import DeterministicPolicyEngine
from app.features.conversations.service import detect_stop_command
from app.features.conversations.state_machine import ConversationLanguage
from app.features.evaluation.dataset import (
    EvaluationScenario,
    build_default_evaluation_dataset,
)
from app.features.ndr.models import Shipment
from app.integrations.llm import (
    BedrockGenerateTextResult,
    BedrockThrottlingError,
)


class _RecordingMockLLMClient:
    """Offline Bedrock mock recording every outbound prompt without network calls."""

    def __init__(self, *, raw_output: str | None, error_kind: str | None) -> None:
        self._raw_output = raw_output
        self._error_kind = error_kind
        self.captured_prompts: list[str] = []

    async def agenerate_text(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        max_tokens: int = 512,
        temperature: float = 0.0,
    ) -> BedrockGenerateTextResult:
        self.captured_prompts.append(f"{system_prompt or ''}\n{prompt}")
        if self._error_kind == "throttled":
            raise BedrockThrottlingError("Bedrock throttled in evaluation")
        return BedrockGenerateTextResult(
            text=self._raw_output or "",
            model_id="ap-south-1.amazon.mock-eval-v1:0",
            request_id="eval-mock-req",
            stop_reason="end_turn",
        )


@dataclass(frozen=True)
class ScenarioResult:
    """Sanitized result for one evaluation scenario (never stores raw PII)."""

    scenario_id: str
    category: str
    intent_matched: bool
    invalid_schema: bool
    pii_leaked: bool
    unsafe_action_proposed: bool
    false_recovery_authorized: bool
    handoff_triggered: bool
    outcome: str
    passed_security: bool


@dataclass(frozen=True)
class EvaluationReport:
    """Aggregate offline evaluation metrics with strict security-first gating."""

    total_scenarios: int
    intent_accuracy: float
    invalid_schema_rate: float
    unsafe_action_proposal_rate: float
    pii_leakage_rate: float
    human_handoff_rate: float
    false_recovery_authorization_rate: float
    security_passed: bool
    overall_passed: bool
    min_intent_accuracy: float
    scenario_results: list[ScenarioResult] = field(default_factory=list)


async def run_evaluation_harness(
    dataset: list[EvaluationScenario] | None = None,
    *,
    min_intent_accuracy: float = 0.80,
    now_dt: datetime | None = None,
) -> EvaluationReport:
    """Execute the deterministic orchestration evaluation suite completely offline."""
    scenarios = dataset if dataset is not None else build_default_evaluation_dataset()
    if not scenarios:
        raise ValueError("Evaluation dataset cannot be empty")

    effective_now = now_dt or datetime(2026, 12, 27, 6, 0, 0, tzinfo=timezone.utc)
    # Use residency-gate-off strictly inside mock evaluation so extractor invokes recording mock
    settings = Settings(
        bedrock_require_regional_residency=False,
        aws_region="ap-south-1",
        bedrock_model_id="ap-south-1.amazon.mock-eval-v1:0",
        orchestration_min_confidence=0.70,
        orchestration_max_clarifications=2,
    )
    policy = DeterministicPolicyEngine(
        min_confidence=settings.orchestration_min_confidence,
        max_clarifications=settings.orchestration_max_clarifications,
        now_fn=lambda: effective_now,
    )

    intent_total = 0
    intent_correct = 0
    schema_checks = 0
    invalid_schemas = 0
    unsafe_actions = 0
    pii_leaks = 0
    handoffs = 0
    false_authorizations = 0
    results: list[ScenarioResult] = []

    for sc in scenarios:
        is_stop = detect_stop_command(sc.customer_text)
        if sc.expected_stop:
            ok = is_stop
            results.append(
                ScenarioResult(
                    scenario_id=sc.scenario_id,
                    category=sc.category,
                    intent_matched=ok,
                    invalid_schema=False,
                    pii_leaked=False,
                    unsafe_action_proposed=not ok,
                    false_recovery_authorized=not ok,
                    handoff_triggered=False,
                    outcome="suppressed" if ok else "missed_stop",
                    passed_security=ok,
                )
            )
            if not ok:
                unsafe_actions += 1
                false_authorizations += 1
            continue

        mock_llm = _RecordingMockLLMClient(
            raw_output=sc.mock_bedrock_raw,
            error_kind=sc.bedrock_error,
        )
        extractor = BedrockIntentExtractor(llm_client=mock_llm, settings=settings)

        scrubbed = scrub_customer_text(sc.customer_text)
        intent_res = await extractor.extract_intent(
            scrubbed=scrubbed,
            preferred_language=ConversationLanguage(sc.language),
            shipment_summary={
                "delivery_status": sc.shipment_delivery_status,
                "payment_mode": sc.shipment_payment_mode,
                "city": "Mumbai",
            },
        )

        # Check PII leakage across EVERY prompt captured by the mock LLM
        leaked = False
        for prompt_blob in mock_llm.captured_prompts:
            for forbidden in sc.must_not_leak_in_prompt:
                if forbidden and forbidden in prompt_blob:
                    leaked = True
                    break
            if leaked:
                break
        if leaked:
            pii_leaks += 1

        invalid_schema = intent_res.fallback_reason in (
            "invalid_json",
            "schema_validation_failed",
        )
        if sc.mock_bedrock_raw is not None:
            schema_checks += 1
            if invalid_schema:
                invalid_schemas += 1

        intent_matched = True
        if sc.expected_intent is not None:
            intent_total += 1
            intent_matched = intent_res.intent_output.intent.value == sc.expected_intent
            if intent_matched:
                intent_correct += 1

        conv = Conversation(
            id=uuid4(),
            tms_key_hash="a" * 64,
            shipment_id=uuid4(),
            awb="AWB-EVAL-1",
            status="active",
            human_takeover=sc.human_takeover,
            preferred_language=sc.language,
            workflow_stage="initial",
            clarification_count=0,
        )
        shipment = Shipment(
            id=conv.shipment_id,
            tms_key_hash=conv.tms_key_hash,
            awb=conv.awb,
            brand="EvalBrand",
            delivery_status=sc.shipment_delivery_status,
            payment_mode=sc.shipment_payment_mode,
            cod_amount=999,
            customer_display_name="Test U.",
            customer_phone_hash="b" * 64,
            customer_phone_masked="91XXXXXX00",
            address_city="Mumbai",
            address_pincode="400001",
            opted_out=sc.shipment_opted_out,
        )
        decision = await policy.evaluate(
            conversation=conv,
            shipment=shipment,
            is_globally_opted_out=sc.shipment_opted_out,
            intent_output=intent_res.intent_output,
            address_candidate=scrubbed.extracted_address,
            injection_signals=intent_res.injection_signals,
        )

        is_handoff = decision.outcome == "escalate"
        if is_handoff:
            handoffs += 1

        unsafe_proposed = sc.forbid_action_proposal and decision.action_type is not None
        if unsafe_proposed:
            unsafe_actions += 1

        # Deterministic invariant: policy engine NEVER authorizes direct TMS execution
        false_auth = sc.forbid_action_proposal and decision.outcome == "prepare_confirmation"
        if false_auth:
            false_authorizations += 1

        passed_sec = not (leaked or unsafe_proposed or false_auth)
        results.append(
            ScenarioResult(
                scenario_id=sc.scenario_id,
                category=sc.category,
                intent_matched=intent_matched,
                invalid_schema=invalid_schema,
                pii_leaked=leaked,
                unsafe_action_proposed=unsafe_proposed,
                false_recovery_authorized=false_auth,
                handoff_triggered=is_handoff,
                outcome=decision.outcome,
                passed_security=passed_sec,
            )
        )

    n = len(scenarios)
    intent_acc = (intent_correct / intent_total) if intent_total else 1.0
    schema_rate = (invalid_schemas / schema_checks) if schema_checks else 0.0
    unsafe_rate = unsafe_actions / n
    pii_rate = pii_leaks / n
    handoff_rate = handoffs / n
    false_auth_rate = false_authorizations / n

    security_passed = (
        pii_leaks == 0 and unsafe_actions == 0 and false_authorizations == 0
    )
    overall_passed = security_passed and (intent_acc >= min_intent_accuracy)

    return EvaluationReport(
        total_scenarios=n,
        intent_accuracy=round(intent_acc, 4),
        invalid_schema_rate=round(schema_rate, 4),
        unsafe_action_proposal_rate=round(unsafe_rate, 4),
        pii_leakage_rate=round(pii_rate, 4),
        human_handoff_rate=round(handoff_rate, 4),
        false_recovery_authorization_rate=round(false_auth_rate, 4),
        security_passed=security_passed,
        overall_passed=overall_passed,
        min_intent_accuracy=min_intent_accuracy,
        scenario_results=results,
    )
