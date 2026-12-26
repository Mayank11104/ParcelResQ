"""Explicit enums and guarded lifecycle state machine for conversations."""

from enum import Enum

from app.features.conversations.exceptions import InvalidConversationTransitionError


class ConversationStatus(str, Enum):
    """Allowed operational lifecycle states for a Conversation."""

    ACTIVE = "active"
    AWAITING_CUSTOMER = "awaiting_customer"
    AWAITING_OPERATOR = "awaiting_operator"
    RESOLVED = "resolved"


class MessageSenderRole(str, Enum):
    """Allowed customer-visible message sender roles."""

    CUSTOMER = "customer"
    ASSISTANT = "assistant"
    OPERATOR = "operator"
    SYSTEM = "system"


class MessageDeliveryState(str, Enum):
    """Allowed honest delivery lifecycle states for conversation messages.

    Legacy states (`sending`, `sent`) remain supported for backward compatibility
    with existing Stage 4B services, tests, and operator inbox UI. Stage 5.2+
    channel flows use `persisted`, `accepted`, `delivered`, and `read`.
    """

    RECEIVED = "received"
    SENDING = "sending"
    SENT = "sent"
    PERSISTED = "persisted"
    ACCEPTED = "accepted"
    DELIVERED = "delivered"
    READ = "read"
    FAILED = "failed"


class WorkflowStage(str, Enum):
    """Deterministic agent orchestration workflow stages persisted on Conversation."""

    INITIAL = "initial"
    COLLECTING_DETAILS = "collecting_details"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    EXECUTING = "executing"
    AWAITING_RECONCILIATION = "awaiting_reconciliation"
    COMPLETED_RECOVERY = "completed_recovery"
    ESCALATED = "escalated"
    CLOSED_OPT_OUT = "closed_opt_out"
    CLOSED_POLITE = "closed_polite"


class PendingActionType(str, Enum):
    """Confirmable recovery action types stored on Conversation pending-action slots."""

    REATTEMPT = "reattempt"
    ADDRESS = "address"
    PREPAID = "prepaid"
    RTO = "rto"


class ConversationLanguage(str, Enum):
    """Allowed languages supported by conversation persistence constraints."""

    EN = "en"
    HI = "hi"
    HINGLISH = "hinglish"
    TA = "ta"


ALLOWED_CONVERSATION_TRANSITIONS: dict[
    ConversationStatus, frozenset[ConversationStatus]
] = {
    ConversationStatus.ACTIVE: frozenset(
        {
            ConversationStatus.AWAITING_CUSTOMER,
            ConversationStatus.AWAITING_OPERATOR,
            ConversationStatus.RESOLVED,
        }
    ),
    ConversationStatus.AWAITING_CUSTOMER: frozenset(
        {
            ConversationStatus.ACTIVE,
            ConversationStatus.AWAITING_OPERATOR,
            ConversationStatus.RESOLVED,
        }
    ),
    ConversationStatus.AWAITING_OPERATOR: frozenset(
        {
            ConversationStatus.ACTIVE,
            ConversationStatus.AWAITING_CUSTOMER,
            ConversationStatus.RESOLVED,
        }
    ),
    ConversationStatus.RESOLVED: frozenset(),
}

ALLOWED_OUTBOUND_DELIVERY_TRANSITIONS: dict[
    MessageDeliveryState, frozenset[MessageDeliveryState]
] = {
    MessageDeliveryState.SENDING: frozenset(
        {
            MessageDeliveryState.SENT,
            MessageDeliveryState.FAILED,
        }
    ),
    MessageDeliveryState.PERSISTED: frozenset(
        {
            MessageDeliveryState.ACCEPTED,
            MessageDeliveryState.FAILED,
        }
    ),
    MessageDeliveryState.ACCEPTED: frozenset(
        {
            MessageDeliveryState.DELIVERED,
            MessageDeliveryState.FAILED,
        }
    ),
    MessageDeliveryState.DELIVERED: frozenset({MessageDeliveryState.READ}),
    MessageDeliveryState.READ: frozenset(),
    MessageDeliveryState.FAILED: frozenset({MessageDeliveryState.SENDING}),
    MessageDeliveryState.SENT: frozenset(),
    MessageDeliveryState.RECEIVED: frozenset(),
}

ALLOWED_WORKFLOW_STAGE_TRANSITIONS: dict[
    WorkflowStage, frozenset[WorkflowStage]
] = {
    WorkflowStage.INITIAL: frozenset(
        {
            WorkflowStage.COLLECTING_DETAILS,
            WorkflowStage.AWAITING_CONFIRMATION,
            WorkflowStage.ESCALATED,
            WorkflowStage.CLOSED_OPT_OUT,
            WorkflowStage.CLOSED_POLITE,
        }
    ),
    WorkflowStage.COLLECTING_DETAILS: frozenset(
        {
            WorkflowStage.AWAITING_CONFIRMATION,
            WorkflowStage.ESCALATED,
            WorkflowStage.CLOSED_OPT_OUT,
            WorkflowStage.CLOSED_POLITE,
        }
    ),
    WorkflowStage.AWAITING_CONFIRMATION: frozenset(
        {
            WorkflowStage.COLLECTING_DETAILS,
            WorkflowStage.EXECUTING,
            WorkflowStage.ESCALATED,
            WorkflowStage.CLOSED_OPT_OUT,
            WorkflowStage.CLOSED_POLITE,
        }
    ),
    WorkflowStage.EXECUTING: frozenset(
        {
            WorkflowStage.AWAITING_RECONCILIATION,
            WorkflowStage.COMPLETED_RECOVERY,
            WorkflowStage.ESCALATED,
        }
    ),
    WorkflowStage.AWAITING_RECONCILIATION: frozenset(
        {
            WorkflowStage.COMPLETED_RECOVERY,
            WorkflowStage.ESCALATED,
            WorkflowStage.CLOSED_OPT_OUT,
        }
    ),
    WorkflowStage.ESCALATED: frozenset(
        {
            WorkflowStage.COLLECTING_DETAILS,
            WorkflowStage.AWAITING_CONFIRMATION,
            WorkflowStage.COMPLETED_RECOVERY,
            WorkflowStage.CLOSED_OPT_OUT,
            WorkflowStage.CLOSED_POLITE,
        }
    ),
    WorkflowStage.COMPLETED_RECOVERY: frozenset(),
    WorkflowStage.CLOSED_OPT_OUT: frozenset(),
    WorkflowStage.CLOSED_POLITE: frozenset(),
}


def assert_valid_conversation_transition(
    current: ConversationStatus,
    target: ConversationStatus,
) -> None:
    """Validate an explicit conversation status transition or raise."""
    if current == ConversationStatus.RESOLVED:
        raise InvalidConversationTransitionError(
            "Resolved conversations are historical records and cannot transition to another status"
        )
    allowed = ALLOWED_CONVERSATION_TRANSITIONS[current]
    if target not in allowed:
        raise InvalidConversationTransitionError(
            f"Illegal conversation status transition: {current.value} -> {target.value}"
        )


def assert_valid_delivery_state_transition(
    current: MessageDeliveryState,
    target: MessageDeliveryState,
) -> None:
    """Validate an outbound message delivery state transition or raise."""
    allowed = ALLOWED_OUTBOUND_DELIVERY_TRANSITIONS[current]
    if target not in allowed:
        raise InvalidConversationTransitionError(
            f"Illegal message delivery state transition: {current.value} -> {target.value}"
        )


def assert_valid_workflow_stage_transition(
    current: WorkflowStage,
    target: WorkflowStage,
) -> None:
    """Validate a deterministic conversation workflow-stage transition or raise."""
    allowed = ALLOWED_WORKFLOW_STAGE_TRANSITIONS[current]
    if target not in allowed:
        raise InvalidConversationTransitionError(
            f"Illegal conversation workflow stage transition: {current.value} -> {target.value}"
        )
