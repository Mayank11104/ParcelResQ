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


class ConversationLeaseConflictError(ConversationError):
    """Raised when another active unexpired worker currently owns the conversation lease."""


class StaleLeaseError(ConversationError):
    """Raised when a worker's lease_id or lease_generation is expired, revoked, or superseded."""


class ConfirmationRejectedError(ConversationError):
    """Raised when a pending recovery confirmation fails atomic execution-claim preconditions."""
