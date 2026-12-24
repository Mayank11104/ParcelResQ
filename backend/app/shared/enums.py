"""Shared domain enums across ParcelResQ modules."""

from enum import Enum, IntEnum


class OperationOutcomeState(str, Enum):
    """Explicit outcome states for external TMS mutations."""

    CONFIRMED_SUCCESS = "confirmed_success"
    CONFIRMED_FAILURE = "confirmed_failure"
    UNKNOWN_PENDING_RECONCILIATION = "unknown_pending_reconciliation"


class RequestPriority(IntEnum):
    """Scheduling priority for outbound Dellivery TMS requests."""

    LIVE = 1
    BACKGROUND = 2
