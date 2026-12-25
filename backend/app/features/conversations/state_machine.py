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
    """Allowed honest delivery lifecycle states for conversation messages."""

    RECEIVED = "received"
    SENDING = "sending"
    SENT = "sent"
    FAILED = "failed"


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
    MessageDeliveryState.FAILED: frozenset({MessageDeliveryState.SENDING}),
    MessageDeliveryState.SENT: frozenset(),
    MessageDeliveryState.RECEIVED: frozenset(),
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
