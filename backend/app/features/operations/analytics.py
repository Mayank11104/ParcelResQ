"""Backend-authoritative analytics aggregation service (persisted evidence only).

Strict metric definitions:
- `customer_accepted_recovery`: conversations that progressed to confirmation,
  execution, reconciliation, or completed recovery (does NOT imply TMS success).
- `confirmed_tms_actions`: `tms_operations` rows with `status='SUCCEEDED'`
  excluding `opt_out`.
- `reattempts_scheduled`: `SUCCEEDED` `reattempt` operations (does NOT imply
  courier attempt or delivery).
- `delivered_shipments`: NDR-linked shipments whose authoritative synced
  `delivery_status == 'DELIVERED'`.
- `verified_rto_avoided`: shipments with BOTH a `SUCCEEDED` ParcelResQ recovery
  operation (`reattempt`, `address`, or `payment_mode`) AND authoritative
  `delivery_status == 'DELIVERED'`.
"""

from datetime import datetime, timedelta, timezone
from typing import Any

from pydantic import BaseModel
from sqlalchemy import case, distinct, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.features.automation.models import RecoveryActivationDecision
from app.features.conversations.models import Conversation, ConversationMessage
from app.features.ndr.models import NdrCase, Shipment
from app.features.recovery.models import CustomerOptOut, TmsOperation
from app.features.recovery.state_machine import OperationStatus


class ReasonAnalyticsBucket(BaseModel):
    reason_code: str
    total_ndrs: int
    confirmed_recoveries: int
    delivered_shipments: int


class AnalyticsSummaryResponse(BaseModel):
    generated_at: datetime
    date_from: datetime | None = None
    date_to: datetime | None = None
    total_ndrs_received: int
    eligible_ndrs: int
    customers_contacted: int
    customers_responded: int
    customer_response_rate: float | None
    customer_accepted_recovery: int
    confirmed_tms_actions: int
    reattempts_scheduled: int
    prepaid_conversions_confirmed: int
    address_corrections_confirmed: int
    courier_attempts: int
    delivered_shipments: int
    verified_rto_avoided: int
    failed_recoveries: int
    avg_resolution_hours: float | None
    by_reason: list[ReasonAnalyticsBucket]
    metric_definitions: dict[str, str]


METRIC_DEFINITIONS: dict[str, str] = {
    "total_ndrs_received": "Count of persisted NDR cases matching the selected date and filter criteria.",
    "eligible_ndrs": "Open NDRs within MAX_NDR_AGE_HOURS whose shipment is currently in NDR status and not opted out.",
    "customers_contacted": "Distinct NDR cases with an activated recovery decision.",
    "customer_response_rate": "Percentage of contacted conversations that received at least one customer reply.",
    "customer_accepted_recovery": "Distinct conversations that progressed to pending confirmation, execution, reconciliation, or completed recovery. Does not mean the courier confirmed the change.",
    "confirmed_tms_actions": "Recovery TMS operations (reattempt, address, prepaid) confirmed as SUCCEEDED by Dellivery TMS.",
    "reattempts_scheduled": "SUCCEEDED reattempt operations confirmed by Dellivery TMS. Does not mean a courier has attempted delivery yet.",
    "prepaid_conversions_confirmed": "SUCCEEDED Cash on Delivery to prepaid conversions confirmed by Dellivery TMS.",
    "address_corrections_confirmed": "SUCCEEDED address updates confirmed by Dellivery TMS.",
    "courier_attempts": "Sum of recorded attempt_no values across matching NDR cases.",
    "delivered_shipments": "Distinct NDR-linked shipments whose authoritative synced status is DELIVERED.",
    "verified_rto_avoided": "Distinct shipments with BOTH a SUCCEEDED ParcelResQ recovery action (reattempt, address, or prepaid) AND authoritative status DELIVERED.",
    "failed_recoveries": "Recovery TMS operations whose status is FAILED.",
    "avg_resolution_hours": "Average hours from conversation creation to resolved_at across resolved conversations in range.",
}


async def compute_analytics_summary(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    settings: Settings,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    reason_code: str | None = None,
    recovery_status: str | None = None,
) -> AnalyticsSummaryResponse:
    now = datetime.now(timezone.utc)
    age_cutoff = now - timedelta(hours=settings.max_ndr_age_hours)

    ndr_conds: list[Any] = [NdrCase.tms_key_hash == tms_key_hash]
    if date_from is not None:
        ndr_conds.append(NdrCase.attempted_at >= date_from)
    if date_to is not None:
        ndr_conds.append(NdrCase.attempted_at <= date_to)
    if reason_code:
        ndr_conds.append(NdrCase.reason_code == reason_code)
    if recovery_status:
        ndr_conds.append(NdrCase.ndr_status == recovery_status)

    total_ndrs = int(
        (
            await session.execute(
                select(func.count()).select_from(NdrCase).where(*ndr_conds)
            )
        ).scalar_one()
    )
    courier_attempts = int(
        (
            await session.execute(
                select(func.coalesce(func.sum(NdrCase.attempt_no), 0))
                .select_from(NdrCase)
                .where(*ndr_conds)
            )
        ).scalar_one()
    )

    opt_out_subq = select(CustomerOptOut.customer_phone_hash).where(
        CustomerOptOut.tms_key_hash == tms_key_hash
    )
    eligible_ndrs = int(
        (
            await session.execute(
                select(func.count(distinct(NdrCase.id)))
                .select_from(NdrCase)
                .join(
                    Shipment,
                    (Shipment.tms_key_hash == NdrCase.tms_key_hash)
                    & (Shipment.id == NdrCase.shipment_id),
                )
                .where(
                    *ndr_conds,
                    NdrCase.ndr_status == "open",
                    NdrCase.attempted_at >= age_cutoff,
                    Shipment.delivery_status == "NDR",
                    Shipment.opted_out.is_(False),
                    Shipment.customer_phone_hash.notin_(opt_out_subq),
                )
            )
        ).scalar_one()
    )

    # Matching NDR IDs for joined conversation / activation / operation scopes
    matching_ndr_ids = select(NdrCase.id).where(*ndr_conds)
    matching_shipment_ids = select(NdrCase.shipment_id).where(*ndr_conds)

    customers_contacted = int(
        (
            await session.execute(
                select(func.count(distinct(RecoveryActivationDecision.ndr_case_id)))
                .where(
                    RecoveryActivationDecision.tms_key_hash == tms_key_hash,
                    RecoveryActivationDecision.decision == "activated",
                    RecoveryActivationDecision.ndr_case_id.in_(matching_ndr_ids),
                )
            )
        ).scalar_one()
    )

    contacted_conv_ids = select(Conversation.id).where(
        Conversation.tms_key_hash == tms_key_hash,
        Conversation.ndr_case_id.in_(matching_ndr_ids),
    )
    customers_responded = int(
        (
            await session.execute(
                select(func.count(distinct(ConversationMessage.conversation_id))).where(
                    ConversationMessage.tms_key_hash == tms_key_hash,
                    ConversationMessage.sender_role == "customer",
                    ConversationMessage.conversation_id.in_(contacted_conv_ids),
                )
            )
        ).scalar_one()
    )
    response_rate: float | None = (
        round((customers_responded / customers_contacted) * 100.0, 2)
        if customers_contacted > 0
        else None
    )

    customer_accepted = int(
        (
            await session.execute(
                select(func.count(distinct(Conversation.id))).where(
                    Conversation.tms_key_hash == tms_key_hash,
                    Conversation.ndr_case_id.in_(matching_ndr_ids),
                    Conversation.workflow_stage.in_(
                        (
                            "awaiting_confirmation",
                            "executing",
                            "awaiting_reconciliation",
                            "completed_recovery",
                        )
                    ),
                )
            )
        ).scalar_one()
    )

    op_conds: list[Any] = [
        TmsOperation.tms_key_hash == tms_key_hash,
        TmsOperation.operation_type.in_(("reattempt", "address", "payment_mode")),
    ]
    if date_from is not None:
        op_conds.append(TmsOperation.created_at >= date_from)
    if date_to is not None:
        op_conds.append(TmsOperation.created_at <= date_to)
    if reason_code or recovery_status:
        op_conds.append(
            or_(
                TmsOperation.ndr_case_id.in_(matching_ndr_ids),
                TmsOperation.shipment_id.in_(matching_shipment_ids),
            )
        )

    op_row = (
        await session.execute(
            select(
                func.coalesce(
                    func.sum(case((TmsOperation.status == OperationStatus.SUCCEEDED.value, 1), else_=0)),
                    0,
                ).label("confirmed_all"),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                (TmsOperation.status == OperationStatus.SUCCEEDED.value)
                                & (TmsOperation.operation_type == "reattempt"),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ).label("reattempts"),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                (TmsOperation.status == OperationStatus.SUCCEEDED.value)
                                & (TmsOperation.operation_type == "payment_mode"),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ).label("prepaid"),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                (TmsOperation.status == OperationStatus.SUCCEEDED.value)
                                & (TmsOperation.operation_type == "address"),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ).label("address"),
                func.coalesce(
                    func.sum(case((TmsOperation.status == OperationStatus.FAILED.value, 1), else_=0)),
                    0,
                ).label("failed"),
            ).where(*op_conds)
        )
    ).one()

    delivered_shipments = int(
        (
            await session.execute(
                select(func.count(distinct(Shipment.id)))
                .join(
                    NdrCase,
                    (NdrCase.tms_key_hash == Shipment.tms_key_hash)
                    & (NdrCase.shipment_id == Shipment.id),
                )
                .where(
                    *ndr_conds,
                    Shipment.delivery_status == "DELIVERED",
                )
            )
        ).scalar_one()
    )

    # Verified RTO avoided requires BOTH a SUCCEEDED ParcelResQ recovery action
    # AND authoritative shipment status DELIVERED.
    verified_rto_avoided = int(
        (
            await session.execute(
                select(func.count(distinct(Shipment.id)))
                .join(
                    TmsOperation,
                    (TmsOperation.tms_key_hash == Shipment.tms_key_hash)
                    & (TmsOperation.shipment_id == Shipment.id),
                )
                .where(
                    Shipment.tms_key_hash == tms_key_hash,
                    Shipment.delivery_status == "DELIVERED",
                    Shipment.id.in_(matching_shipment_ids),
                    TmsOperation.status == OperationStatus.SUCCEEDED.value,
                    TmsOperation.operation_type.in_(("reattempt", "address", "payment_mode")),
                )
            )
        ).scalar_one()
    )

    avg_res_seconds = (
        await session.execute(
            select(
                func.avg(
                    func.extract("epoch", Conversation.resolved_at - Conversation.created_at)
                )
            ).where(
                Conversation.tms_key_hash == tms_key_hash,
                Conversation.ndr_case_id.in_(matching_ndr_ids),
                Conversation.status == "resolved",
                Conversation.resolved_at.is_not(None),
            )
        )
    ).scalar_one_or_none()
    avg_resolution_hours = (
        round(float(avg_res_seconds) / 3600.0, 2)
        if avg_res_seconds is not None and float(avg_res_seconds) >= 0
        else None
    )

    reason_rows = (
        await session.execute(
            select(
                NdrCase.reason_code,
                func.count(distinct(NdrCase.id)).label("total_ndrs"),
                func.count(
                    distinct(
                        case(
                            (
                                (TmsOperation.status == OperationStatus.SUCCEEDED.value)
                                & (
                                    TmsOperation.operation_type.in_(
                                        ("reattempt", "address", "payment_mode")
                                    )
                                ),
                                NdrCase.id,
                            ),
                            else_=None,
                        )
                    )
                ).label("confirmed"),
                func.count(
                    distinct(
                        case(
                            (Shipment.delivery_status == "DELIVERED", Shipment.id),
                            else_=None,
                        )
                    )
                ).label("delivered"),
            )
            .select_from(NdrCase)
            .join(
                Shipment,
                (Shipment.tms_key_hash == NdrCase.tms_key_hash)
                & (Shipment.id == NdrCase.shipment_id),
            )
            .outerjoin(
                TmsOperation,
                (TmsOperation.tms_key_hash == NdrCase.tms_key_hash)
                & (TmsOperation.shipment_id == NdrCase.shipment_id),
            )
            .where(*ndr_conds)
            .group_by(NdrCase.reason_code)
            .order_by(func.count(distinct(NdrCase.id)).desc())
        )
    ).all()

    return AnalyticsSummaryResponse(
        generated_at=now,
        date_from=date_from,
        date_to=date_to,
        total_ndrs_received=total_ndrs,
        eligible_ndrs=eligible_ndrs,
        customers_contacted=customers_contacted,
        customers_responded=customers_responded,
        customer_response_rate=response_rate,
        customer_accepted_recovery=customer_accepted,
        confirmed_tms_actions=int(op_row.confirmed_all),
        reattempts_scheduled=int(op_row.reattempts),
        prepaid_conversions_confirmed=int(op_row.prepaid),
        address_corrections_confirmed=int(op_row.address),
        courier_attempts=courier_attempts,
        delivered_shipments=delivered_shipments,
        verified_rto_avoided=verified_rto_avoided,
        failed_recoveries=int(op_row.failed),
        avg_resolution_hours=avg_resolution_hours,
        by_reason=[
            ReasonAnalyticsBucket(
                reason_code=r.reason_code,
                total_ndrs=int(r.total_ndrs),
                confirmed_recoveries=int(r.confirmed),
                delivered_shipments=int(r.delivered),
            )
            for r in reason_rows
        ],
        metric_definitions=METRIC_DEFINITIONS,
    )
