"""Contract-aware HTTP outcome classification for Dellivery TMS write endpoints.

Only endpoint-specific responses whose documented semantics establish rejection
BEFORE mutation may be classified as CONFIRMED_FAILURE. All ambiguous 4xx/409,
404, undocumented error codes, timeouts, 5xx exhaustions, and transport errors
route through read-only reconciliation and settle as
UNKNOWN_PENDING_RECONCILIATION if the desired shipment state is not verified.

Evidence basis (verified live against Dellivery TMS sandbox):
- All authenticated endpoints reject invalid/missing Bearer tokens prior to
  handler execution with HTTP 401/403.
- POST /v1/shipments/{awb}/reattempt rejects invalid dates with HTTP 422 and
  error.code in {"BAD_DATE", "SUNDAY"} before mutating shipment state.
- No error codes for /address, /payment-mode, /rto, or /opt-out have been
  verified as pre-mutation rejections from Dellivery documentation, so their
  non-auth 4xx responses conservatively require reconciliation.
"""

from app.shared.enums import OperationOutcomeState

CONFIRMED_AUTH_FAILURE_STATUSES: frozenset[int] = frozenset({401, 403})
PRE_MUTATION_VALIDATION_STATUSES: frozenset[int] = frozenset({400, 422})

# Strictly evidence-backed pre-mutation validation error codes per operation_type.
# Do NOT add undocumented or guessed codes here.
VERIFIED_PRE_MUTATION_ERROR_CODES: dict[str, frozenset[str]] = {
    "reattempt": frozenset({"BAD_DATE", "SUNDAY"}),
    "address": frozenset(),
    "payment_mode": frozenset(),
    "rto": frozenset(),
    "opt_out": frozenset(),
}


def is_confirmed_write_failure(
    operation_type: str,
    status_code: int | None,
    error_code: str | None,
) -> bool:
    """Return True ONLY when (operation_type, status_code, error_code) proves no mutation occurred."""
    if status_code is None:
        return False
    if status_code in CONFIRMED_AUTH_FAILURE_STATUSES:
        return True
    if status_code == 409:
        # 409 can represent an idempotency or already-processed conflict; never safe as FAILED.
        return False
    if status_code in PRE_MUTATION_VALIDATION_STATUSES and error_code:
        allowed_codes = VERIFIED_PRE_MUTATION_ERROR_CODES.get(
            operation_type, frozenset()
        )
        return error_code.strip().upper() in allowed_codes
    return False


def classify_tms_write_error(
    operation_type: str,
    status_code: int | None,
    error_code: str | None,
) -> OperationOutcomeState:
    """Classify a failed or ambiguous TMS write response strictly by contract."""
    if is_confirmed_write_failure(operation_type, status_code, error_code):
        return OperationOutcomeState.CONFIRMED_FAILURE
    return OperationOutcomeState.UNKNOWN_PENDING_RECONCILIATION
