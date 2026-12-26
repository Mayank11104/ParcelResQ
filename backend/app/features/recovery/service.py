"""Safe Recovery Management orchestration service.

Persists every TMS write BEFORE calling the external TMS, atomically claims
concurrent executions, enforces deterministic rules, reconciles uncertain
outcomes via GET /v1/shipments/{awb}, and retries only with the original key.
"""

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.features.ndr.models import Shipment
from app.features.recovery.models import TmsOperation
from app.features.recovery.repository import (
    MIN_STALE_IN_PROGRESS_SECONDS,
    RecoveryResourceNotFoundError,
    claim_for_reconciliation,
    claim_pending_operation,
    compute_request_fingerprint,
    create_or_get_operation,
    finalize_operation,
    get_operation_by_id,
    get_operation_by_idempotency_key,
    get_tenant_ndr_case,
    get_tenant_shipment,
    is_customer_opted_out,
    list_operations,
    sanitize_request_payload,
    transition_reconciling_to_in_progress,
)
from app.features.recovery.rules import (
    validate_address_fields,
    validate_not_opted_out,
    validate_pincode_serviceable,
    validate_prepaid_eligible,
    validate_reattempt_rules,
    validate_rto_rules,
)
from app.features.recovery.schemas import (
    ReconcileOperationRequest,
    RecoveryAddressRequest,
    RecoveryOptOutRequest,
    RecoveryPrepaidRequest,
    RecoveryReattemptRequest,
    RecoveryRtoRequest,
    TmsOperationListResponse,
    TmsOperationResponse,
)
from app.features.recovery.state_machine import OperationStatus
from app.integrations.dellivery_tms import (
    AddressUpdateRequest,
    DelliveryTMSClient,
    DelliveryTMSError,
    PaymentModeRequest,
    ReattemptRequest,
    RtoRequest,
    ShipmentDetail,
    ShipmentMutationResponse,
    TMSOperationResult,
    WriteIntent,
    generate_idempotency_key,
    is_confirmed_write_failure,
)
from app.shared.dependencies import TenantContext
from app.shared.enums import OperationOutcomeState, RequestPriority
from app.shared.security import InvalidPaymentLinkError, validate_payment_link

DEFAULT_MAX_DISPATCH_ATTEMPTS = 5
DEFAULT_RETRY_BASE_SECONDS = 30.0
DEFAULT_RETRY_MAX_SECONDS = 900.0


def compute_retry_backoff(
    attempt_count: int,
    *,
    base_seconds: float = DEFAULT_RETRY_BASE_SECONDS,
    max_seconds: float = DEFAULT_RETRY_MAX_SECONDS,
) -> timedelta:
    """Compute bounded exponential backoff for durable next_retry_at scheduling."""
    exponent = max(0, attempt_count - 1)
    seconds = min(max_seconds, base_seconds * (2**exponent))
    return timedelta(seconds=max(0.0, seconds))


def to_operation_response(op: TmsOperation) -> TmsOperationResponse:
    """Map ORM TmsOperation to sanitized API schema."""
    payment_link: str | None = None
    if isinstance(op.response_payload, dict):
        raw_link = op.response_payload.get("payment_link")
        if isinstance(raw_link, str) and raw_link:
            payment_link = raw_link

    return TmsOperationResponse(
        id=op.id,
        awb=op.awb,
        ndr_case_id=op.ndr_case_id,
        operation_type=op.operation_type,
        status=op.status,
        idempotency_key=op.idempotency_key,
        request_payload=op.request_payload,
        response_payload=op.response_payload,
        payment_link=payment_link,
        attempt_count=op.attempt_count,
        last_error_code=op.last_error_code,
        last_error_message=op.last_error_message,
        started_at=op.started_at,
        completed_at=op.completed_at,
        reconciled_at=op.reconciled_at,
        reconciliation_outcome=op.reconciliation_outcome,
        created_at=op.created_at,
        updated_at=op.updated_at,
    )


class RecoveryService:
    """Deterministic orchestration layer wrapping durable ledger + TMS client."""

    def __init__(
        self,
        *,
        now_fn: Callable[[], datetime] | None = None,
        clock_fn: Callable[[], datetime] | None = None,
        stale_in_progress_seconds: int = MIN_STALE_IN_PROGRESS_SECONDS,
        max_dispatch_attempts: int = DEFAULT_MAX_DISPATCH_ATTEMPTS,
        retry_base_seconds: float = DEFAULT_RETRY_BASE_SECONDS,
        retry_max_seconds: float = DEFAULT_RETRY_MAX_SECONDS,
    ) -> None:
        if stale_in_progress_seconds < MIN_STALE_IN_PROGRESS_SECONDS:
            raise ValueError(
                f"stale_in_progress_seconds must be >= {MIN_STALE_IN_PROGRESS_SECONDS}"
            )
        if max_dispatch_attempts < 1:
            raise ValueError("max_dispatch_attempts must be >= 1")
        self._now_fn = now_fn
        # Separate wall-clock hook for DB timestamps/stale checks/retry backoff so
        # IST rule-date overrides (`now_fn`) never skew real PostgreSQL timestamps.
        self._clock_fn = clock_fn
        self._stale_in_progress_seconds = stale_in_progress_seconds
        self._max_dispatch_attempts = max_dispatch_attempts
        self._retry_base_seconds = retry_base_seconds
        self._retry_max_seconds = retry_max_seconds

    def _effective_now(self) -> datetime:
        if self._clock_fn is not None:
            now = self._clock_fn()
            if now.tzinfo is None:
                return now.replace(tzinfo=timezone.utc)
            return now
        return datetime.now(timezone.utc)

    def _next_retry_at(self, attempt_count: int, now: datetime) -> datetime | None:
        if attempt_count >= self._max_dispatch_attempts:
            return None
        return now + compute_retry_backoff(
            attempt_count,
            base_seconds=self._retry_base_seconds,
            max_seconds=self._retry_max_seconds,
        )

    async def _load_tenant_targets(
        self,
        session: AsyncSession,
        *,
        tenant: TenantContext,
        awb: str,
        ndr_case_id: UUID | None,
    ) -> Shipment:
        shipment = await get_tenant_shipment(
            session, tms_key_hash=tenant.tms_key_hash, awb=awb
        )
        if shipment is None:
            raise RecoveryResourceNotFoundError(
                f"Shipment {awb} not found for tenant"
            )
        if ndr_case_id is not None:
            ndr_case = await get_tenant_ndr_case(
                session,
                tms_key_hash=tenant.tms_key_hash,
                ndr_case_id=ndr_case_id,
                awb=awb,
            )
            if ndr_case is None:
                raise RecoveryResourceNotFoundError(
                    f"NDR case {ndr_case_id} for AWB {awb} not found for tenant"
                )
        return shipment

    @staticmethod
    def _build_key_and_fingerprint(
        *,
        operation_type: str,
        awb: str,
        ndr_case_id: UUID | None,
        logical_id: str | None,
        caller_idempotency_key: str | None,
        canonical_payload: dict[str, Any],
    ) -> tuple[str, str]:
        resolved_logical_id = logical_id or (
            str(ndr_case_id) if ndr_case_id else "default"
        )
        key = (
            caller_idempotency_key.strip()
            if caller_idempotency_key and caller_idempotency_key.strip()
            else generate_idempotency_key(
                operation_type,
                awb,
                resolved_logical_id,
                canonical_payload,
            )
        )
        fingerprint = compute_request_fingerprint(
            operation_type,
            awb,
            ndr_case_id,
            canonical_payload,
        )
        return key, fingerprint

    async def _persist_and_execute(
        self,
        session: AsyncSession,
        *,
        tenant: TenantContext,
        shipment: Shipment,
        ndr_case_id: UUID | None,
        operation_type: str,
        idempotency_key: str,
        request_fingerprint: str,
        canonical_payload: dict[str, Any],
        tms_call: Callable[[str], Any],
        tms_client: DelliveryTMSClient | None = None,
    ) -> TmsOperation:
        sanitized_req = sanitize_request_payload(operation_type, canonical_payload)
        op, created_new = await create_or_get_operation(
            session,
            tms_key_hash=tenant.tms_key_hash,
            shipment_id=shipment.id,
            awb=shipment.awb,
            ndr_case_id=ndr_case_id,
            operation_type=operation_type,
            idempotency_key=idempotency_key,
            request_fingerprint=request_fingerprint,
            sanitized_request_payload=sanitized_req,
        )
        await session.commit()

        if not created_new and op.status != OperationStatus.PENDING.value:
            # Duplicate logical request: never execute a second write
            return op

        claimed = await claim_pending_operation(
            session, tms_key_hash=tenant.tms_key_hash, operation_id=op.id
        )
        await session.commit()
        if claimed is None:
            # Another concurrent request already claimed this PENDING row
            refreshed = await get_operation_by_id(
                session, tms_key_hash=tenant.tms_key_hash, operation_id=op.id
            )
            assert refreshed is not None
            return refreshed

        # Execute external TMS call outside open DB write transaction
        tms_result: TMSOperationResult = await tms_call(idempotency_key)
        final_op = await self._persist_tms_outcome(
            session,
            tenant=tenant,
            operation_id=claimed.id,
            tms_result=tms_result,
            tms_client=tms_client,
            awb=shipment.awb,
        )
        await session.commit()
        return final_op

    @staticmethod
    def _has_external_prepaid_signal(shipment: ShipmentDetail) -> bool:
        return shipment.payment_mode != "COD" or any(
            entry.event == "PAYMENT_LINK_SENT" for entry in shipment.timeline
        )

    @staticmethod
    def _mutation_from_shipment(
        shipment: ShipmentDetail, validated_link: str | None
    ) -> ShipmentMutationResponse:
        return ShipmentMutationResponse(
            awb=shipment.awb,
            status=shipment.status,
            next_attempt=shipment.next_attempt,
            address=shipment.address,
            payment_mode=shipment.payment_mode,
            payment_link=validated_link,
            opted_out=shipment.opted_out,
        )

    async def _handle_invalid_payment_link_outcome(
        self,
        session: AsyncSession,
        *,
        tenant: TenantContext,
        operation_id: UUID,
        tms_attempts: int,
        tms_client: DelliveryTMSClient | None,
        awb: str | None,
        priority: RequestPriority = RequestPriority.LIVE,
    ) -> TmsOperation:
        """Verify external state read-only without blindly marking FAILED or retrying."""
        detail: ShipmentDetail | None = None
        if tms_client is not None and awb:
            try:
                detail = await tms_client.get_shipment(
                    awb, api_key=tenant.raw_api_key, priority=priority
                )
            except DelliveryTMSError:
                detail = None

        now = self._effective_now()
        if detail is not None and self._has_external_prepaid_signal(detail):
            if detail.payment_link is not None:
                try:
                    safe_link = validate_payment_link(detail.payment_link)
                    return await finalize_operation(
                        session,
                        tms_key_hash=tenant.tms_key_hash,
                        operation_id=operation_id,
                        target_status=OperationStatus.SUCCEEDED,
                        tms_attempts_increment=tms_attempts,
                        mutation_response=self._mutation_from_shipment(detail, safe_link),
                        reconciliation_outcome="TIMELINE_MATCHED",
                        mark_reconciled=True,
                        now=now,
                    )
                except InvalidPaymentLinkError:
                    pass
            return await finalize_operation(
                session,
                tms_key_hash=tenant.tms_key_hash,
                operation_id=operation_id,
                target_status=OperationStatus.UNKNOWN_PENDING_RECONCILIATION,
                tms_attempts_increment=tms_attempts,
                mutation_response=None,
                error_code="INVALID_PAYMENT_LINK",
                error_message="TMS confirmed prepaid conversion externally, but payment link failed HTTPS validation",
                reconciliation_outcome="EXTERNAL_MUTATION_CONFIRMED_UNSAFE_LINK",
                mark_reconciled=True,
                next_retry_at=self._next_retry_at(max(1, tms_attempts), now),
                now=now,
            )

        return await finalize_operation(
            session,
            tms_key_hash=tenant.tms_key_hash,
            operation_id=operation_id,
            target_status=OperationStatus.UNKNOWN_PENDING_RECONCILIATION,
            tms_attempts_increment=tms_attempts,
            mutation_response=None,
            error_code="INVALID_PAYMENT_LINK",
            error_message="TMS returned an invalid or unsafe payment link; external outcome requires reconciliation",
            reconciliation_outcome="UNSAFE_PAYMENT_LINK",
            mark_reconciled=detail is not None,
            next_retry_at=self._next_retry_at(max(1, tms_attempts), now),
            now=now,
        )

    async def _persist_tms_outcome(
        self,
        session: AsyncSession,
        *,
        tenant: TenantContext,
        operation_id: UUID,
        tms_result: TMSOperationResult,
        tms_client: DelliveryTMSClient | None = None,
        awb: str | None = None,
        priority: RequestPriority = RequestPriority.LIVE,
    ) -> TmsOperation:
        op = await get_operation_by_id(
            session, tms_key_hash=tenant.tms_key_hash, operation_id=operation_id
        )
        operation_type = op.operation_type if op is not None else ""
        resolved_awb = awb or (op.awb if op is not None else None)
        now = self._effective_now()

        # Route invalid payment link detected either in client or service through read-only verification
        if tms_result.error_code == "INVALID_PAYMENT_LINK" and (
            tms_result.outcome_state != OperationOutcomeState.CONFIRMED_FAILURE
        ):
            return await self._handle_invalid_payment_link_outcome(
                session,
                tenant=tenant,
                operation_id=operation_id,
                tms_attempts=tms_result.attempts,
                tms_client=tms_client,
                awb=resolved_awb,
                priority=priority,
            )

        effective_outcome = tms_result.outcome_state
        effective_data = tms_result.data
        reconciled_shipment = tms_result.reconciled_from_shipment
        err_code = tms_result.error_code
        err_msg = tms_result.error_message

        if effective_outcome == OperationOutcomeState.CONFIRMED_SUCCESS:
            if effective_data is not None and effective_data.payment_link is not None:
                try:
                    validate_payment_link(effective_data.payment_link)
                except InvalidPaymentLinkError:
                    return await self._handle_invalid_payment_link_outcome(
                        session,
                        tenant=tenant,
                        operation_id=operation_id,
                        tms_attempts=tms_result.attempts,
                        tms_client=tms_client,
                        awb=resolved_awb or effective_data.awb,
                        priority=priority,
                    )
            target = OperationStatus.SUCCEEDED
            recon_outcome = (
                "TIMELINE_MATCHED" if reconciled_shipment is not None else None
            )
            mark_reconciled = reconciled_shipment is not None
            next_retry_at: datetime | None = None
        elif effective_outcome == OperationOutcomeState.CONFIRMED_FAILURE and is_confirmed_write_failure(
            operation_type, tms_result.last_http_status, err_code
        ):
            target = OperationStatus.FAILED
            recon_outcome = None
            mark_reconciled = False
            next_retry_at = None
        else:
            # Guard against blanket CONFIRMED_FAILURE from callers/transports when contract
            # does not prove pre-mutation rejection: attempt read-only reconciliation if not yet run.
            if (
                effective_outcome == OperationOutcomeState.CONFIRMED_FAILURE
                and tms_client is not None
                and op is not None
                and reconciled_shipment is None
            ):
                intent, _ = self._build_reconciliation_intent_and_replay(
                    op=op,
                    tenant=tenant,
                    tms_client=tms_client,
                    address_override=None,
                )
                if intent is not None:
                    recon_res = await tms_client.reconcile_write(
                        intent,
                        idempotency_key=op.idempotency_key,
                        api_key=tenant.raw_api_key,
                        priority=priority,
                    )
                    reconciled_shipment = recon_res.reconciled_from_shipment
                    if recon_res.outcome_state == OperationOutcomeState.CONFIRMED_SUCCESS:
                        return await self._persist_tms_outcome(
                            session,
                            tenant=tenant,
                            operation_id=operation_id,
                            tms_result=recon_res,
                            tms_client=tms_client,
                            awb=resolved_awb,
                            priority=priority,
                        )
            target = OperationStatus.UNKNOWN_PENDING_RECONCILIATION
            effective_data = None
            recon_outcome = "UNCONFIRMED"
            mark_reconciled = reconciled_shipment is not None
            effective_attempts = max(
                op.attempt_count if op is not None else 0,
                tms_result.attempts,
            )
            next_retry_at = self._next_retry_at(max(1, effective_attempts), now)

        return await finalize_operation(
            session,
            tms_key_hash=tenant.tms_key_hash,
            operation_id=operation_id,
            target_status=target,
            tms_attempts_increment=tms_result.attempts,
            mutation_response=effective_data,
            error_code=err_code,
            error_message=err_msg,
            reconciliation_outcome=recon_outcome,
            mark_reconciled=mark_reconciled,
            next_retry_at=next_retry_at,
            clear_next_retry_at=(target == OperationStatus.UNKNOWN_PENDING_RECONCILIATION and next_retry_at is None),
            audit_metadata_updates=(
                {"last_http_status": tms_result.last_http_status}
                if tms_result.last_http_status is not None
                else None
            ),
            now=now,
        )

    async def execute_reattempt(
        self,
        session: AsyncSession,
        *,
        tenant: TenantContext,
        tms_client: DelliveryTMSClient,
        request: RecoveryReattemptRequest,
    ) -> TmsOperationResponse:
        target_date, normalized_slot = validate_reattempt_rules(
            request.date,
            request.slot,
            request.note,
            now_fn=self._now_fn,
        )
        canonical = {
            "date": target_date.isoformat(),
            "slot": normalized_slot,
            "note": request.note.strip(),
        }
        shipment = await self._load_tenant_targets(
            session, tenant=tenant, awb=request.awb, ndr_case_id=request.ndr_case_id
        )
        key, fingerprint = self._build_key_and_fingerprint(
            operation_type="reattempt",
            awb=shipment.awb,
            ndr_case_id=request.ndr_case_id,
            logical_id=request.logical_id,
            caller_idempotency_key=request.idempotency_key,
            canonical_payload=canonical,
        )
        existing = await get_operation_by_idempotency_key(
            session, tms_key_hash=tenant.tms_key_hash, idempotency_key=key
        )
        if existing is not None and existing.request_fingerprint == fingerprint and existing.status != OperationStatus.PENDING.value:
            return to_operation_response(existing)

        if existing is None:
            opted_out = await is_customer_opted_out(
                session,
                tms_key_hash=tenant.tms_key_hash,
                customer_phone_hash=shipment.customer_phone_hash,
            )
            validate_not_opted_out(shipment, is_globally_opted_out=opted_out)
            if shipment.delivery_status == "RTO_CONFIRMED":
                from app.features.recovery.rules import RecoveryRuleError

                raise RecoveryRuleError(
                    "ALREADY_RTO",
                    f"Shipment {shipment.awb} is already marked RTO_CONFIRMED",
                )

        tms_req = ReattemptRequest(**canonical)
        op = await self._persist_and_execute(
            session,
            tenant=tenant,
            shipment=shipment,
            ndr_case_id=request.ndr_case_id,
            operation_type="reattempt",
            idempotency_key=key,
            request_fingerprint=fingerprint,
            canonical_payload=canonical,
            tms_call=lambda idem_key: tms_client.schedule_reattempt(
                shipment.awb,
                tms_req,
                idempotency_key=idem_key,
                api_key=tenant.raw_api_key,
                priority=RequestPriority.LIVE,
            ),
            tms_client=tms_client,
        )
        return to_operation_response(op)

    async def execute_address_update(
        self,
        session: AsyncSession,
        *,
        tenant: TenantContext,
        tms_client: DelliveryTMSClient,
        request: RecoveryAddressRequest,
    ) -> TmsOperationResponse:
        shipment = await self._load_tenant_targets(
            session, tenant=tenant, awb=request.awb, ndr_case_id=request.ndr_case_id
        )
        clean_line1, clean_landmark, resolved_city, clean_pincode = (
            validate_address_fields(
                line1=request.line1,
                landmark=request.landmark,
                pincode=request.pincode,
                city=request.city,
                fallback_city=shipment.address_city,
            )
        )
        canonical = {
            "line1": clean_line1,
            "landmark": clean_landmark,
            "city": resolved_city,
            "pincode": clean_pincode,
        }
        key, fingerprint = self._build_key_and_fingerprint(
            operation_type="address",
            awb=shipment.awb,
            ndr_case_id=request.ndr_case_id,
            logical_id=request.logical_id,
            caller_idempotency_key=request.idempotency_key,
            canonical_payload=canonical,
        )
        existing = await get_operation_by_idempotency_key(
            session, tms_key_hash=tenant.tms_key_hash, idempotency_key=key
        )
        if existing is not None and existing.request_fingerprint == fingerprint and existing.status != OperationStatus.PENDING.value:
            return to_operation_response(existing)

        if existing is None:
            opted_out = await is_customer_opted_out(
                session,
                tms_key_hash=tenant.tms_key_hash,
                customer_phone_hash=shipment.customer_phone_hash,
            )
            validate_not_opted_out(shipment, is_globally_opted_out=opted_out)
            if shipment.delivery_status == "RTO_CONFIRMED":
                from app.features.recovery.rules import RecoveryRuleError

                raise RecoveryRuleError(
                    "ALREADY_RTO",
                    f"Shipment {shipment.awb} is already marked RTO_CONFIRMED",
                )
            await validate_pincode_serviceable(
                clean_pincode,
                tms_client=tms_client,
                api_key=tenant.raw_api_key,
            )

        tms_req = AddressUpdateRequest(**canonical)
        op = await self._persist_and_execute(
            session,
            tenant=tenant,
            shipment=shipment,
            ndr_case_id=request.ndr_case_id,
            operation_type="address",
            idempotency_key=key,
            request_fingerprint=fingerprint,
            canonical_payload=canonical,
            tms_call=lambda idem_key: tms_client.update_address(
                shipment.awb,
                tms_req,
                idempotency_key=idem_key,
                api_key=tenant.raw_api_key,
                priority=RequestPriority.LIVE,
            ),
            tms_client=tms_client,
        )
        return to_operation_response(op)

    async def execute_prepaid(
        self,
        session: AsyncSession,
        *,
        tenant: TenantContext,
        tms_client: DelliveryTMSClient,
        request: RecoveryPrepaidRequest,
    ) -> TmsOperationResponse:
        shipment = await self._load_tenant_targets(
            session, tenant=tenant, awb=request.awb, ndr_case_id=request.ndr_case_id
        )
        canonical = {"mode": "prepaid"}
        key, fingerprint = self._build_key_and_fingerprint(
            operation_type="payment_mode",
            awb=shipment.awb,
            ndr_case_id=request.ndr_case_id,
            logical_id=request.logical_id,
            caller_idempotency_key=request.idempotency_key,
            canonical_payload=canonical,
        )
        existing = await get_operation_by_idempotency_key(
            session, tms_key_hash=tenant.tms_key_hash, idempotency_key=key
        )
        if existing is not None and existing.request_fingerprint == fingerprint and existing.status != OperationStatus.PENDING.value:
            return to_operation_response(existing)

        if existing is None:
            opted_out = await is_customer_opted_out(
                session,
                tms_key_hash=tenant.tms_key_hash,
                customer_phone_hash=shipment.customer_phone_hash,
            )
            validate_not_opted_out(shipment, is_globally_opted_out=opted_out)
            validate_prepaid_eligible(shipment)

        op = await self._persist_and_execute(
            session,
            tenant=tenant,
            shipment=shipment,
            ndr_case_id=request.ndr_case_id,
            operation_type="payment_mode",
            idempotency_key=key,
            request_fingerprint=fingerprint,
            canonical_payload=canonical,
            tms_call=lambda idem_key: tms_client.switch_to_prepaid(
                shipment.awb,
                idempotency_key=idem_key,
                api_key=tenant.raw_api_key,
                priority=RequestPriority.LIVE,
            ),
            tms_client=tms_client,
        )
        return to_operation_response(op)

    async def execute_rto(
        self,
        session: AsyncSession,
        *,
        tenant: TenantContext,
        tms_client: DelliveryTMSClient,
        request: RecoveryRtoRequest,
    ) -> TmsOperationResponse:
        shipment = await self._load_tenant_targets(
            session, tenant=tenant, awb=request.awb, ndr_case_id=request.ndr_case_id
        )
        clean_reason = request.reason.strip()
        canonical = {"reason": clean_reason}
        key, fingerprint = self._build_key_and_fingerprint(
            operation_type="rto",
            awb=shipment.awb,
            ndr_case_id=request.ndr_case_id,
            logical_id=request.logical_id,
            caller_idempotency_key=request.idempotency_key,
            canonical_payload=canonical,
        )
        existing = await get_operation_by_idempotency_key(
            session, tms_key_hash=tenant.tms_key_hash, idempotency_key=key
        )
        if existing is not None and existing.request_fingerprint == fingerprint and existing.status != OperationStatus.PENDING.value:
            return to_operation_response(existing)

        if existing is None:
            opted_out = await is_customer_opted_out(
                session,
                tms_key_hash=tenant.tms_key_hash,
                customer_phone_hash=shipment.customer_phone_hash,
            )
            validate_not_opted_out(shipment, is_globally_opted_out=opted_out)
            validate_rto_rules(shipment, clean_reason)

        tms_req = RtoRequest(reason=clean_reason)
        op = await self._persist_and_execute(
            session,
            tenant=tenant,
            shipment=shipment,
            ndr_case_id=request.ndr_case_id,
            operation_type="rto",
            idempotency_key=key,
            request_fingerprint=fingerprint,
            canonical_payload=canonical,
            tms_call=lambda idem_key: tms_client.confirm_rto(
                shipment.awb,
                tms_req,
                idempotency_key=idem_key,
                api_key=tenant.raw_api_key,
                priority=RequestPriority.LIVE,
            ),
            tms_client=tms_client,
        )
        return to_operation_response(op)

    async def execute_opt_out(
        self,
        session: AsyncSession,
        *,
        tenant: TenantContext,
        tms_client: DelliveryTMSClient,
        request: RecoveryOptOutRequest,
    ) -> TmsOperationResponse:
        shipment = await self._load_tenant_targets(
            session, tenant=tenant, awb=request.awb, ndr_case_id=request.ndr_case_id
        )
        canonical: dict[str, Any] = {}
        key, fingerprint = self._build_key_and_fingerprint(
            operation_type="opt_out",
            awb=shipment.awb,
            ndr_case_id=request.ndr_case_id,
            logical_id=request.logical_id,
            caller_idempotency_key=request.idempotency_key,
            canonical_payload=canonical,
        )
        existing = await get_operation_by_idempotency_key(
            session, tms_key_hash=tenant.tms_key_hash, idempotency_key=key
        )
        if existing is not None and existing.request_fingerprint == fingerprint and existing.status != OperationStatus.PENDING.value:
            return to_operation_response(existing)

        op = await self._persist_and_execute(
            session,
            tenant=tenant,
            shipment=shipment,
            ndr_case_id=request.ndr_case_id,
            operation_type="opt_out",
            idempotency_key=key,
            request_fingerprint=fingerprint,
            canonical_payload=canonical,
            tms_call=lambda idem_key: tms_client.register_opt_out(
                shipment.awb,
                idempotency_key=idem_key,
                api_key=tenant.raw_api_key,
                priority=RequestPriority.LIVE,
            ),
            tms_client=tms_client,
        )
        return to_operation_response(op)

    async def reconcile_operation(
        self,
        session: AsyncSession,
        *,
        tenant: TenantContext,
        tms_client: DelliveryTMSClient,
        operation_id: UUID,
        address_override: ReconcileOperationRequest | None = None,
        retry_if_absent: bool = True,
        respect_next_retry_at: bool = False,
        priority: RequestPriority = RequestPriority.LIVE,
    ) -> TmsOperationResponse:
        """Reconcile an uncertain or crashed IN_PROGRESS operation against TMS.

        1. Transition atomically to RECONCILING (enforcing >= 120s stale threshold).
        2. Inspect GET /v1/shipments/{awb}.
        3. If confirmed on TMS -> SUCCEEDED + update local records.
        4. If absent on TMS and safe payload is available -> transition RECONCILING ->
           IN_PROGRESS and replay POST with the ORIGINAL idempotency_key.
        5. Otherwise keep UNKNOWN_PENDING_RECONCILIATION and schedule next_retry_at.
        """
        now = self._effective_now()
        op = await claim_for_reconciliation(
            session,
            tms_key_hash=tenant.tms_key_hash,
            operation_id=operation_id,
            stale_in_progress_seconds=self._stale_in_progress_seconds,
            now=now,
            respect_next_retry_at=respect_next_retry_at,
        )
        await session.commit()

        intent, replay_fn = self._build_reconciliation_intent_and_replay(
            op=op,
            tenant=tenant,
            tms_client=tms_client,
            address_override=address_override,
            priority=priority,
        )

        # Step 1: Always check GET /v1/shipments/{awb} before retrying any write
        had_link_error = (
            op.operation_type == "payment_mode"
            and op.last_error_code == "INVALID_PAYMENT_LINK"
        )
        external_prepaid_seen = False

        if intent is not None:
            recon_res = await tms_client.reconcile_write(
                intent,
                idempotency_key=op.idempotency_key,
                api_key=tenant.raw_api_key,
                priority=priority,
            )
            if (
                op.operation_type == "payment_mode"
                and recon_res.reconciled_from_shipment is not None
                and self._has_external_prepaid_signal(recon_res.reconciled_from_shipment)
            ):
                external_prepaid_seen = True

            if recon_res.outcome_state == OperationOutcomeState.CONFIRMED_SUCCESS:
                link_valid = True
                raw_link = recon_res.data.payment_link if recon_res.data else None
                if raw_link is not None:
                    try:
                        validate_payment_link(raw_link)
                    except InvalidPaymentLinkError:
                        link_valid = False
                elif had_link_error:
                    # Previously flagged unsafe link and still no valid HTTPS link delivered
                    link_valid = False

                if link_valid:
                    prev_hist = list((op.audit_metadata or {}).get("reconciliation_history", []))
                    prev_hist.append(
                        {
                            "at": now.isoformat(),
                            "prev_status": op.status,
                            "outcome": "TIMELINE_MATCHED",
                            "replay_suppressed": had_link_error or external_prepaid_seen,
                        }
                    )
                    final_op = await finalize_operation(
                        session,
                        tms_key_hash=tenant.tms_key_hash,
                        operation_id=op.id,
                        target_status=OperationStatus.SUCCEEDED,
                        mutation_response=recon_res.data,
                        reconciliation_outcome="TIMELINE_MATCHED",
                        mark_reconciled=True,
                        audit_metadata_updates={
                            "reconciliation_history": prev_hist[-20:],
                        },
                        now=now,
                    )
                    resp = to_operation_response(final_op)
                    await session.commit()
                    return resp

                unresolved_link = await finalize_operation(
                    session,
                    tms_key_hash=tenant.tms_key_hash,
                    operation_id=op.id,
                    target_status=OperationStatus.UNKNOWN_PENDING_RECONCILIATION,
                    mutation_response=None,
                    error_code="INVALID_PAYMENT_LINK",
                    error_message="TMS confirmed prepaid conversion externally, but payment link failed HTTPS validation",
                    reconciliation_outcome="EXTERNAL_MUTATION_CONFIRMED_UNSAFE_LINK",
                    mark_reconciled=True,
                    next_retry_at=self._next_retry_at(max(1, op.attempt_count), now),
                    now=now,
                )
                resp = to_operation_response(unresolved_link)
                await session.commit()
                return resp

            # Never blindly replay a potentially completed prepaid conversion
            suppress_replay = had_link_error or external_prepaid_seen
            if (
                not suppress_replay
                and retry_if_absent
                and recon_res.reconciled_from_shipment is not None
                and replay_fn is not None
            ):
                await transition_reconciling_to_in_progress(
                    session, tms_key_hash=tenant.tms_key_hash, operation_id=op.id
                )
                await session.commit()
                replay_res = await replay_fn(op.idempotency_key)
                final_op = await self._persist_tms_outcome(
                    session,
                    tenant=tenant,
                    operation_id=op.id,
                    tms_result=replay_res,
                    tms_client=tms_client,
                    awb=op.awb,
                    priority=priority,
                )
                await session.commit()
                return to_operation_response(final_op)

        # Still uncertain (TMS GET failed, unsafe link persisted, or address redacted)
        existing_audit = dict(op.audit_metadata or {})
        reconcile_attempts = int(existing_audit.get("reconcile_attempts", 0)) + 1
        effective_retry_count = max(op.attempt_count, reconcile_attempts)
        outcome_label = (
            "EXTERNAL_MUTATION_CONFIRMED_UNSAFE_LINK"
            if external_prepaid_seen
            else ("UNSAFE_PAYMENT_LINK" if had_link_error else "UNCONFIRMED")
        )
        prev_hist = list(existing_audit.get("reconciliation_history", []))
        prev_hist.append(
            {
                "at": now.isoformat(),
                "prev_status": op.status,
                "outcome": outcome_label,
                "replay_suppressed": bool(
                    had_link_error
                    or external_prepaid_seen
                    or existing_audit.get("suppress_auto_replay")
                    or not retry_if_absent
                ),
            }
        )
        if intent is None or effective_retry_count >= self._max_dispatch_attempts:
            next_retry = None
            audit_updates: dict[str, Any] = {
                "reconcile_attempts": reconcile_attempts,
                "auto_retry_exhausted": True,
                "reconciliation_history": prev_hist[-20:],
            }
        else:
            next_retry = self._next_retry_at(effective_retry_count, now)
            audit_updates = {
                "reconcile_attempts": reconcile_attempts,
                "reconciliation_history": prev_hist[-20:],
            }
        unresolved = await finalize_operation(
            session,
            tms_key_hash=tenant.tms_key_hash,
            operation_id=op.id,
            target_status=OperationStatus.UNKNOWN_PENDING_RECONCILIATION,
            mutation_response=None,
            error_code=(
                "INVALID_PAYMENT_LINK"
                if (had_link_error or external_prepaid_seen)
                else op.last_error_code
            ),
            error_message=(
                op.last_error_message
                if (had_link_error or external_prepaid_seen)
                else op.last_error_message
            ),
            reconciliation_outcome=outcome_label,
            mark_reconciled=True,
            next_retry_at=next_retry,
            clear_next_retry_at=(next_retry is None),
            audit_metadata_updates=audit_updates,
            now=now,
        )
        resp = to_operation_response(unresolved)
        await session.commit()
        return resp

    @staticmethod
    def _build_reconciliation_intent_and_replay(
        *,
        op: TmsOperation,
        tenant: TenantContext,
        tms_client: DelliveryTMSClient,
        address_override: ReconcileOperationRequest | None,
        priority: RequestPriority = RequestPriority.LIVE,
    ) -> tuple[WriteIntent | None, Callable[[str], Any] | None]:
        p = op.request_payload
        if op.operation_type == "reattempt":
            req = ReattemptRequest(
                date=p["date"], slot=p["slot"], note=p.get("note", "")
            )
            return (
                WriteIntent(operation_type="reattempt", awb=op.awb, reattempt=req),
                lambda k: tms_client.schedule_reattempt(
                    op.awb,
                    req,
                    idempotency_key=k,
                    api_key=tenant.raw_api_key,
                    priority=priority,
                ),
            )
        if op.operation_type == "payment_mode":
            req = PaymentModeRequest(mode="prepaid")
            return (
                WriteIntent(operation_type="payment_mode", awb=op.awb, payment_mode=req),
                lambda k: tms_client.switch_to_prepaid(
                    op.awb,
                    idempotency_key=k,
                    api_key=tenant.raw_api_key,
                    priority=priority,
                ),
            )
        if op.operation_type == "rto":
            req = RtoRequest(reason=p["reason"])
            return (
                WriteIntent(operation_type="rto", awb=op.awb, rto=req),
                lambda k: tms_client.confirm_rto(
                    op.awb,
                    req,
                    idempotency_key=k,
                    api_key=tenant.raw_api_key,
                    priority=priority,
                ),
            )
        if op.operation_type == "opt_out":
            return (
                WriteIntent(operation_type="opt_out", awb=op.awb),
                lambda k: tms_client.register_opt_out(
                    op.awb,
                    idempotency_key=k,
                    api_key=tenant.raw_api_key,
                    priority=priority,
                ),
            )
        if op.operation_type == "address":
            if address_override is not None and address_override.line1:
                req = AddressUpdateRequest(
                    line1=address_override.line1,
                    landmark=address_override.landmark or p.get("landmark", ""),
                    city=address_override.city or p.get("city", ""),
                    pincode=address_override.pincode or p.get("pincode", ""),
                )
                return (
                    WriteIntent(operation_type="address", awb=op.awb, address=req),
                    lambda k: tms_client.update_address(
                        op.awb, req, idempotency_key=k, api_key=tenant.raw_api_key
                    ),
                )
            return None, None
        return None, None

    async def get_operations(
        self,
        session: AsyncSession,
        *,
        tenant: TenantContext,
        awb: str | None = None,
        status: str | None = None,
        operation_type: str | None = None,
        page: int = 1,
        per_page: int = 20,
    ) -> TmsOperationListResponse:
        rows, total = await list_operations(
            session,
            tms_key_hash=tenant.tms_key_hash,
            awb=awb,
            status=status,
            operation_type=operation_type,
            page=page,
            per_page=per_page,
        )
        import math

        total_pages = math.ceil(total / per_page) if total > 0 else 0
        return TmsOperationListResponse(
            items=[to_operation_response(row) for row in rows],
            page=page,
            per_page=per_page,
            total=total,
            total_pages=total_pages,
        )

    async def get_operation_detail(
        self,
        session: AsyncSession,
        *,
        tenant: TenantContext,
        operation_id: UUID,
    ) -> TmsOperationResponse:
        op = await get_operation_by_id(
            session, tms_key_hash=tenant.tms_key_hash, operation_id=operation_id
        )
        if op is None:
            raise RecoveryResourceNotFoundError("TMS operation not found")
        return to_operation_response(op)
