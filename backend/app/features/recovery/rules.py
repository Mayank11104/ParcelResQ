"""Deterministic business rules engine for ParcelResQ recovery actions.

Operates completely independently of any LLM or customer messaging layer.
"""

import re
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.features.ndr.models import Shipment
from app.integrations.dellivery_tms import (
    DelliveryTMSClient,
    PincodeServiceabilityResponse,
)
from app.shared.enums import RequestPriority


def _load_ist_zone() -> tzinfo:
    try:
        return ZoneInfo("Asia/Kolkata")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=5, minutes=30), name="Asia/Kolkata")


IST_ZONE: tzinfo = _load_ist_zone()
ALLOWED_REATTEMPT_SLOTS: frozenset[str] = frozenset(
    {"morning", "afternoon", "evening"}
)
_PINCODE_RE = re.compile(r"^[1-9][0-9]{5}$")
_DIGIT_RE = re.compile(r"\d")
_PROHIBITED_PROMISE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bdiscounts?\b", re.IGNORECASE),
    re.compile(r"\brefund(s|ed|ing)?\b", re.IGNORECASE),
    re.compile(r"\bcashback\b", re.IGNORECASE),
    re.compile(r"\bfree\s+(delivery|shipping)\b", re.IGNORECASE),
    re.compile(r"\bcoupon(s)?\b", re.IGNORECASE),
    re.compile(r"\bpromo(\s*code)?\b", re.IGNORECASE),
    re.compile(r"\b\d+\s*%\s*off\b", re.IGNORECASE),
    re.compile(r"\bwaive(d|r)?\b", re.IGNORECASE),
    re.compile(r"\bguaranteed?\s+delivery\b", re.IGNORECASE),
    re.compile(r"\bmoney\s*back\b", re.IGNORECASE),
)


class RecoveryRuleError(Exception):
    """Raised when a deterministic business or safety rule rejects a recovery request."""

    def __init__(
        self,
        error_code: str,
        message: str,
        *,
        status_code: int = 422,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.status_code = status_code


def validate_no_prohibited_promises(text: str | None) -> None:
    """Reject unauthorized discount, refund, free-delivery, or guarantee promises."""
    if not text:
        return
    for pattern in _PROHIBITED_PROMISE_PATTERNS:
        if pattern.search(text):
            raise RecoveryRuleError(
                "PROHIBITED_PROMISE",
                "Unauthorized promise (discount, refund, free delivery, or guarantee) is not permitted",
            )


def current_ist_date(now_fn: Callable[[], datetime] | None = None) -> date:
    """Return today's date in Asia/Kolkata."""
    now = now_fn() if now_fn is not None else datetime.now(IST_ZONE)
    if now.tzinfo is None:
        now = now.replace(tzinfo=IST_ZONE)
    return now.astimezone(IST_ZONE).date()


def validate_reattempt_rules(
    date_str: str,
    slot: str,
    note: str = "",
    *,
    now_fn: Callable[[], datetime] | None = None,
) -> tuple[date, str]:
    """Enforce IST today..today+3 window, Sunday exclusion, allowed slots, and safety."""
    try:
        target_date = date.fromisoformat(date_str.strip())
    except ValueError as exc:
        raise RecoveryRuleError(
            "BAD_DATE",
            "date must be a valid YYYY-MM-DD calendar date",
        ) from exc

    today_ist = current_ist_date(now_fn)
    max_date = today_ist + timedelta(days=3)

    if target_date < today_ist:
        raise RecoveryRuleError(
            "PAST_DATE",
            f"Reattempt date {target_date.isoformat()} cannot be earlier than today ({today_ist.isoformat()}) in IST",
        )
    if target_date > max_date:
        raise RecoveryRuleError(
            "OUT_OF_WINDOW",
            f"Reattempt date {target_date.isoformat()} must be between {today_ist.isoformat()} and {max_date.isoformat()} (IST)",
        )
    if target_date.weekday() == 6:
        raise RecoveryRuleError(
            "SUNDAY",
            "Reattempt deliveries are not permitted on Sundays",
        )

    normalized_slot = slot.strip().lower()
    if normalized_slot not in ALLOWED_REATTEMPT_SLOTS:
        raise RecoveryRuleError(
            "INVALID_SLOT",
            "slot must be one of: morning, afternoon, evening",
        )

    validate_no_prohibited_promises(note)
    return target_date, normalized_slot


def validate_address_fields(
    *,
    line1: str,
    landmark: str,
    pincode: str,
    city: str | None,
    fallback_city: str,
) -> tuple[str, str, str, str]:
    """Validate required address completeness without invoking TMS yet."""
    clean_line1 = line1.strip()
    clean_landmark = landmark.strip()
    clean_pincode = pincode.strip()

    if len(clean_line1) < 5 or not _DIGIT_RE.search(clean_line1):
        raise RecoveryRuleError(
            "INCOMPLETE_ADDRESS",
            "Address line1 must include a house/flat number and street/building details",
        )
    if len(clean_landmark) < 2:
        raise RecoveryRuleError(
            "MISSING_LANDMARK",
            "A nearby landmark is required for address updates",
        )
    if not _PINCODE_RE.match(clean_pincode):
        raise RecoveryRuleError(
            "INVALID_PINCODE",
            "Pincode must be a valid 6-digit Indian postal code",
        )

    resolved_city = (city or "").strip() or fallback_city.strip()
    if not resolved_city:
        raise RecoveryRuleError(
            "MISSING_CITY",
            "City is required when shipment has no fallback city",
        )

    validate_no_prohibited_promises(clean_line1)
    validate_no_prohibited_promises(clean_landmark)
    return clean_line1, clean_landmark, resolved_city, clean_pincode


async def validate_pincode_serviceable(
    pincode: str,
    *,
    tms_client: DelliveryTMSClient,
    api_key: str,
) -> PincodeServiceabilityResponse:
    """Validate pincode format and delivery serviceability via Dellivery TMS."""
    result = await tms_client.check_pincode(
        pincode,
        api_key=api_key,
        priority=RequestPriority.LIVE,
    )
    if not result.valid:
        raise RecoveryRuleError(
            "INVALID_PINCODE",
            f"Pincode {pincode} was rejected as invalid by Dellivery TMS",
        )
    if not result.serviceable:
        raise RecoveryRuleError(
            "UNSERVICEABLE_PINCODE",
            f"Pincode {pincode} is currently not serviceable by Dellivery",
        )
    return result


def validate_not_opted_out(
    shipment: Shipment, *, is_globally_opted_out: bool
) -> None:
    """Block recovery outreach/mutations once customer opt-out is confirmed."""
    if shipment.opted_out or is_globally_opted_out:
        raise RecoveryRuleError(
            "CUSTOMER_OPTED_OUT",
            "Customer has opted out; further delivery recovery actions are prohibited",
        )


def validate_shipment_not_terminal_rto(shipment: Shipment) -> None:
    """Prevent non-idempotent mutations on an already RTO-confirmed shipment."""
    if shipment.delivery_status == "RTO_CONFIRMED":
        raise RecoveryRuleError(
            "ALREADY_RTO",
            f"Shipment {shipment.awb} is already marked RTO_CONFIRMED",
        )


def validate_prepaid_eligible(shipment: Shipment) -> None:
    """Ensure COD-to-prepaid conversion runs only for COD shipments."""
    validate_shipment_not_terminal_rto(shipment)
    if shipment.payment_mode != "COD":
        raise RecoveryRuleError(
            "INVALID_PAYMENT_MODE",
            f"Shipment {shipment.awb} has payment_mode={shipment.payment_mode}; only COD orders can switch to prepaid",
        )


def validate_rto_rules(shipment: Shipment, reason: str) -> str:
    """Validate RTO reason and shipment eligibility."""
    validate_shipment_not_terminal_rto(shipment)
    clean_reason = reason.strip()
    if len(clean_reason) < 3:
        raise RecoveryRuleError(
            "MISSING_RTO_REASON",
            "An explicit cancellation or refusal reason is required to confirm RTO",
        )
    validate_no_prohibited_promises(clean_reason)
    return clean_reason
