"""Shipment timeline reconciliation for ambiguous TMS write outcomes."""

from dataclasses import dataclass

from app.integrations.dellivery_tms.schemas import (
    AddressUpdateRequest,
    PaymentModeRequest,
    ReattemptRequest,
    RtoRequest,
    ShipmentDetail,
    ShipmentMutationResponse,
)


@dataclass(frozen=True)
class WriteIntent:
    """Normalized representation of a write operation for post-timeout verification."""

    operation_type: str
    awb: str
    reattempt: ReattemptRequest | None = None
    address: AddressUpdateRequest | None = None
    payment_mode: PaymentModeRequest | None = None
    rto: RtoRequest | None = None


def _matches_reattempt(shipment: ShipmentDetail, req: ReattemptRequest) -> bool:
    if (
        shipment.status == "REATTEMPT_SCHEDULED"
        and shipment.next_attempt is not None
        and shipment.next_attempt.date == req.date
        and shipment.next_attempt.slot == req.slot
    ):
        return True
    expected_prefix = f"{req.date} {req.slot}"
    return any(
        entry.event == "REATTEMPT_SCHEDULED" and entry.detail.startswith(expected_prefix)
        for entry in shipment.timeline
    )


def _matches_address(shipment: ShipmentDetail, req: AddressUpdateRequest) -> bool:
    addr = shipment.address
    address_fields_match = (
        addr.line1 == req.line1
        and (addr.landmark or "") == req.landmark
        and addr.city == req.city
        and addr.pincode == req.pincode
    )
    timeline_match = any(
        entry.event == "ADDRESS_UPDATED"
        and req.line1 in entry.detail
        and req.pincode in entry.detail
        for entry in shipment.timeline
    )
    return address_fields_match and timeline_match


def _matches_prepaid(shipment: ShipmentDetail) -> bool:
    timeline_match = any(
        entry.event == "PAYMENT_LINK_SENT" for entry in shipment.timeline
    )
    return shipment.payment_mode == "PREPAID_PENDING" or (
        bool(shipment.payment_link) and timeline_match
    )


def _matches_rto(shipment: ShipmentDetail) -> bool:
    return shipment.status == "RTO_CONFIRMED"


def _matches_opt_out(shipment: ShipmentDetail) -> bool:
    return shipment.opted_out or any(
        entry.event == "CUSTOMER_OPTED_OUT" for entry in shipment.timeline
    )


def reconcile_shipment_operation(
    shipment: ShipmentDetail,
    intent: WriteIntent,
) -> ShipmentMutationResponse | None:
    """Verify whether an ambiguous write already succeeded on the Dellivery TMS.

    Returns a ShipmentMutationResponse ONLY when shipment state/timeline provides
    unambiguous verification. Returns None otherwise so callers treat the result
    as unknown_pending_reconciliation rather than falsely reporting success.
    """
    matched = False
    if intent.operation_type == "reattempt" and intent.reattempt is not None:
        matched = _matches_reattempt(shipment, intent.reattempt)
    elif intent.operation_type == "address" and intent.address is not None:
        matched = _matches_address(shipment, intent.address)
    elif intent.operation_type == "payment_mode" and intent.payment_mode is not None:
        matched = _matches_prepaid(shipment)
    elif intent.operation_type == "rto" and intent.rto is not None:
        matched = _matches_rto(shipment)
    elif intent.operation_type == "opt_out":
        matched = _matches_opt_out(shipment)

    if not matched:
        return None

    return ShipmentMutationResponse(
        awb=shipment.awb,
        status=shipment.status,
        next_attempt=shipment.next_attempt,
        address=shipment.address,
        payment_mode=shipment.payment_mode,
        payment_link=shipment.payment_link,
        opted_out=shipment.opted_out,
    )
