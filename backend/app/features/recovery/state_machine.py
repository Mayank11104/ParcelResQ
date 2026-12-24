"""Explicit operation status enum and guarded FSM transitions for tms_operations."""

from enum import Enum


class OperationStatus(str, Enum):
    """Durable lifecycle states for a persisted TMS write operation."""

    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    UNKNOWN_PENDING_RECONCILIATION = "UNKNOWN_PENDING_RECONCILIATION"
    RECONCILING = "RECONCILING"
    CANCELLED = "CANCELLED"


ALLOWED_OPERATION_TRANSITIONS: dict[OperationStatus, frozenset[OperationStatus]] = {
    OperationStatus.PENDING: frozenset(
        {OperationStatus.IN_PROGRESS, OperationStatus.CANCELLED}
    ),
    OperationStatus.IN_PROGRESS: frozenset(
        {
            OperationStatus.SUCCEEDED,
            OperationStatus.FAILED,
            OperationStatus.UNKNOWN_PENDING_RECONCILIATION,
        }
    ),
    OperationStatus.UNKNOWN_PENDING_RECONCILIATION: frozenset(
        {OperationStatus.RECONCILING, OperationStatus.CANCELLED}
    ),
    OperationStatus.RECONCILING: frozenset(
        {
            OperationStatus.SUCCEEDED,
            OperationStatus.FAILED,
            OperationStatus.IN_PROGRESS,
            OperationStatus.UNKNOWN_PENDING_RECONCILIATION,
        }
    ),
    OperationStatus.SUCCEEDED: frozenset(),
    OperationStatus.FAILED: frozenset(),
    OperationStatus.CANCELLED: frozenset(),
}

TERMINAL_OPERATION_STATUSES: frozenset[OperationStatus] = frozenset(
    {
        OperationStatus.SUCCEEDED,
        OperationStatus.FAILED,
        OperationStatus.CANCELLED,
    }
)


class InvalidOperationTransitionError(Exception):
    """Raised when attempting an illegal OperationStatus state transition."""

    def __init__(self, current: OperationStatus, target: OperationStatus) -> None:
        super().__init__(
            f"Illegal operation state transition: {current.value} -> {target.value}"
        )
        self.current = current
        self.target = target


def assert_valid_transition(
    current: OperationStatus, target: OperationStatus
) -> OperationStatus:
    """Validate an operation state transition and return the target status."""
    allowed = ALLOWED_OPERATION_TRANSITIONS.get(current, frozenset())
    if target not in allowed:
        raise InvalidOperationTransitionError(current, target)
    return target
