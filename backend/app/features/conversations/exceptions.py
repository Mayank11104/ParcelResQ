"""Domain exceptions for Stage 4B conversation repository and service layers."""


class ConversationError(Exception):
    """Base exception for conversation persistence and lifecycle errors."""


class ConversationNotFoundError(ConversationError):
    """Raised when a requested NDR case, conversation, or message is missing for this tenant."""


class ConversationValidationError(ConversationError):
    """Raised when conversation, message, or note input violates validation constraints."""


class InvalidConversationTransitionError(ConversationError):
    """Raised when an operation violates conversation lifecycle or takeover rules."""


class ConversationConflictError(ConversationError):
    """Raised on uniqueness conflicts, idempotency mismatches, or database integrity errors."""
