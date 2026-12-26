"""PostgreSQL-backed single-process dispatcher for unfinished TMS operations.

Discovers eligible PENDING, stale IN_PROGRESS (>= 120s), and due
UNKNOWN_PENDING_RECONCILIATION rows from `tms_operations`, claims each row
atomically without holding database locks during external HTTP I/O, and reuses
the shared DelliveryTMSClient (25 RPM per-key limiter) and RecoveryService.

Compatible with ParcelResQ's single-backend-process deployment assumption.
Does NOT run NDR polling, reminders, or conversation processing workers.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.features.recovery.models import TmsOperation
from app.features.recovery.repository import (
    MIN_STALE_IN_PROGRESS_SECONDS,
    OperationNotDueError,
    claim_pending_operation,
    discover_unfinished_operations,
    finalize_operation,
    get_operation_by_id,
)
from app.features.recovery.service import (
    DEFAULT_MAX_DISPATCH_ATTEMPTS,
    RecoveryService,
)
from app.features.recovery.state_machine import (
    InvalidOperationTransitionError,
    OperationStatus,
)
from app.integrations.dellivery_tms import DelliveryTMSClient
from app.shared.dependencies import TenantContext
from app.shared.enums import RequestPriority

logger = logging.getLogger(__name__)

TenantResolver = Callable[[str], Awaitable[TenantContext | None]]


@dataclass(frozen=True)
class DispatchCycleResult:
    """Summary metrics from a single durable dispatch sweep."""

    discovered: int = 0
    dispatched: int = 0
    reconciled: int = 0
    skipped: int = 0
    failed: int = 0


def _extract_last_http_status(op: TmsOperation) -> int | None:
    raw = (op.audit_metadata or {}).get("last_http_status")
    return raw if isinstance(raw, int) and not isinstance(raw, bool) else None


def _should_replay_on_background_reconcile(
    op: TmsOperation, *, max_attempts: int
) -> bool:
    """Replay absent mutations only on explicit retryable HTTP 429/5xx within cap.

    Abandoned IN_PROGRESS rows (last_http_status is None), unexpected dispatch
    exceptions (suppress_auto_replay=True), and ambiguous 4xx/409 responses are
    checked read-only via GET /v1/shipments/{awb} without blindly repeating an
    uncertain mutation.
    """
    if op.attempt_count >= max_attempts:
        return False
    audit = op.audit_metadata or {}
    if audit.get("suppress_auto_replay") is True:
        return False
    last_http_status = _extract_last_http_status(op)
    if last_http_status is None:
        return False
    return last_http_status >= 500 or last_http_status == 429


class TmsOperationDispatcher:
    """Single-winner, restart-safe dispatcher wrapping existing ledger claims."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        tms_client: DelliveryTMSClient,
        tenant_resolver: TenantResolver,
        recovery_service: RecoveryService | None = None,
        max_attempts: int = DEFAULT_MAX_DISPATCH_ATTEMPTS,
        stale_in_progress_seconds: int = MIN_STALE_IN_PROGRESS_SECONDS,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        if stale_in_progress_seconds < MIN_STALE_IN_PROGRESS_SECONDS:
            raise ValueError(
                f"stale_in_progress_seconds must be >= {MIN_STALE_IN_PROGRESS_SECONDS}"
            )
        self._session_factory = session_factory
        self._tms_client = tms_client
        self._tenant_resolver = tenant_resolver
        self._now_fn = now_fn
        self._max_attempts = max_attempts
        self._stale_in_progress_seconds = stale_in_progress_seconds
        self._recovery_service = recovery_service or RecoveryService(
            clock_fn=now_fn,
            stale_in_progress_seconds=stale_in_progress_seconds,
            max_dispatch_attempts=max_attempts,
        )

    def _effective_now(self) -> datetime:
        if self._now_fn is not None:
            now = self._now_fn()
            if now.tzinfo is None:
                return now.replace(tzinfo=timezone.utc)
            return now
        return datetime.now(timezone.utc)

    async def dispatch_operation(
        self,
        *,
        tms_key_hash: str,
        operation_id: UUID,
        priority: RequestPriority = RequestPriority.BACKGROUND,
        operation_types: tuple[str, ...] | None = None,
    ) -> str:
        """Attempt single-winner dispatch or reconciliation for one durable operation.

        Returns one of: 'dispatched', 'reconciled', 'skipped'.
        Database transactions stay short and NEVER span external HTTP requests.
        """
        tenant = await self._tenant_resolver(tms_key_hash)
        if tenant is None or tenant.tms_key_hash != tms_key_hash:
            logger.warning(
                "Skipping unfinished TMS op_id=%s; no server credential bound for tenant=%s",
                operation_id,
                tms_key_hash[:8],
            )
            return "skipped"

        async with self._session_factory() as session:
            op = await get_operation_by_id(
                session, tms_key_hash=tms_key_hash, operation_id=operation_id
            )
            if op is None:
                return "skipped"
            if operation_types is not None and op.operation_type not in operation_types:
                return "skipped"
            status_val = OperationStatus(op.status)
            attempt_count = op.attempt_count
            last_http_status = _extract_last_http_status(op)
            op_id = op.id
            op_type = op.operation_type
            op_awb = op.awb
            op_idem_key = op.idempotency_key
            op_snapshot = op

        now = self._effective_now()

        if status_val == OperationStatus.PENDING:
            if attempt_count >= self._max_attempts:
                return "skipped"

            # Short TX 1: single-winner atomic claim PENDING -> IN_PROGRESS
            async with self._session_factory() as session:
                claimed = await claim_pending_operation(
                    session,
                    tms_key_hash=tms_key_hash,
                    operation_id=op_id,
                    now=now,
                )
                await session.commit()
            if claimed is None:
                return "skipped"

            _, dispatch_fn = self._recovery_service._build_reconciliation_intent_and_replay(
                op=claimed,
                tenant=tenant,
                tms_client=self._tms_client,
                address_override=None,
                priority=priority,
            )
            if dispatch_fn is None:
                # Redacted address payloads cannot be blindly dispatched without override
                async with self._session_factory() as session:
                    await finalize_operation(
                        session,
                        tms_key_hash=tms_key_hash,
                        operation_id=claimed.id,
                        target_status=OperationStatus.UNKNOWN_PENDING_RECONCILIATION,
                        error_code="MISSING_DISPATCH_PAYLOAD",
                        error_message="Pending operation payload is redacted and requires manual reconciliation",
                        reconciliation_outcome="UNCONFIRMED",
                        mark_reconciled=False,
                        clear_next_retry_at=True,
                        now=self._effective_now(),
                    )
                    await session.commit()
                return "dispatched"

            # External HTTP I/O strictly outside any database transaction or row lock
            try:
                tms_result = await dispatch_fn(op_idem_key)
            except Exception as exc:
                err_now = self._effective_now()
                async with self._session_factory() as session:
                    await finalize_operation(
                        session,
                        tms_key_hash=tms_key_hash,
                        operation_id=claimed.id,
                        target_status=OperationStatus.UNKNOWN_PENDING_RECONCILIATION,
                        error_code="DISPATCH_EXCEPTION",
                        error_message=(
                            f"Unexpected error during TMS dispatch ({type(exc).__name__})"
                        ),
                        reconciliation_outcome="UNCONFIRMED",
                        mark_reconciled=False,
                        next_retry_at=self._recovery_service._next_retry_at(
                            max(1, claimed.attempt_count), err_now
                        ),
                        audit_metadata_updates={
                            "dispatch_exception": type(exc).__name__,
                            "suppress_auto_replay": True,
                        },
                        now=err_now,
                    )
                    await session.commit()
                logger.warning(
                    "TMS dispatch exception op_id=%s type=%s exc=%s; marked UNKNOWN_PENDING_RECONCILIATION",
                    op_id,
                    op_type,
                    type(exc).__name__,
                )
                return "dispatched"

            # Short TX 2: persist contract-classified outcome independently of conversation state
            try:
                async with self._session_factory() as session:
                    await self._recovery_service._persist_tms_outcome(
                        session,
                        tenant=tenant,
                        operation_id=claimed.id,
                        tms_result=tms_result,
                        tms_client=self._tms_client,
                        awb=op_awb,
                        priority=priority,
                    )
                    await session.commit()
            except Exception as exc:
                err_now = self._effective_now()
                async with self._session_factory() as session:
                    await finalize_operation(
                        session,
                        tms_key_hash=tms_key_hash,
                        operation_id=claimed.id,
                        target_status=OperationStatus.UNKNOWN_PENDING_RECONCILIATION,
                        error_code="POST_DISPATCH_PERSIST_ERROR",
                        error_message=(
                            f"Unexpected error persisting TMS outcome ({type(exc).__name__})"
                        ),
                        reconciliation_outcome="UNCONFIRMED",
                        mark_reconciled=False,
                        next_retry_at=self._recovery_service._next_retry_at(
                            max(1, claimed.attempt_count), err_now
                        ),
                        audit_metadata_updates={
                            "persist_exception": type(exc).__name__,
                            "suppress_auto_replay": True,
                        },
                        now=err_now,
                    )
                    await session.commit()
                logger.warning(
                    "Post-dispatch persistence error op_id=%s type=%s exc=%s; marked UNKNOWN_PENDING_RECONCILIATION",
                    op_id,
                    op_type,
                    type(exc).__name__,
                )
                return "dispatched"

            logger.info(
                "Dispatched pending TMS operation op_id=%s type=%s tenant=%s priority=%s",
                op_id,
                op_type,
                tms_key_hash[:8],
                priority.name,
            )
            return "dispatched"

        if status_val in (
            OperationStatus.IN_PROGRESS,
            OperationStatus.UNKNOWN_PENDING_RECONCILIATION,
        ):
            retry_if_absent = _should_replay_on_background_reconcile(
                op_snapshot, max_attempts=self._max_attempts
            )
            # Reconcile opens short TXs internally and never holds locks during HTTP
            try:
                async with self._session_factory() as session:
                    recon_resp = await self._recovery_service.reconcile_operation(
                        session,
                        tenant=tenant,
                        tms_client=self._tms_client,
                        operation_id=op_id,
                        retry_if_absent=retry_if_absent,
                        respect_next_retry_at=True,
                        priority=priority,
                    )
            except (InvalidOperationTransitionError, OperationNotDueError):
                return "skipped"

            # Escalate linked conversation cleanly if auto-reconciliation is exhausted
            if recon_resp.status == OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value:
                async with self._session_factory() as session:
                    refreshed_op = await get_operation_by_id(
                        session, tms_key_hash=tms_key_hash, operation_id=op_id
                    )
                    exhausted = bool(
                        refreshed_op is not None
                        and (refreshed_op.audit_metadata or {}).get("auto_retry_exhausted")
                        is True
                    )
                if exhausted:
                    await self._escalate_unresolved_conversation(
                        tms_key_hash=tms_key_hash,
                        operation_id=op_id,
                    )

            logger.info(
                "Reconciled TMS operation op_id=%s type=%s prev_status=%s prev_http=%s tenant=%s",
                op_id,
                op_type,
                status_val.value,
                last_http_status,
                tms_key_hash[:8],
            )
            return "reconciled"

        return "skipped"

    async def _escalate_unresolved_conversation(
        self,
        *,
        tms_key_hash: str,
        operation_id: UUID,
    ) -> None:
        from sqlalchemy import update
        from app.features.conversations.models import Conversation
        from app.features.conversations.state_machine import (
            ConversationStatus,
            WorkflowStage,
        )

        now = self._effective_now()
        async with self._session_factory() as session:
            await session.execute(
                update(Conversation)
                .where(
                    Conversation.tms_key_hash == tms_key_hash,
                    Conversation.active_tms_operation_id == operation_id,
                    Conversation.status != ConversationStatus.RESOLVED.value,
                    Conversation.workflow_stage.notin_(
                        (
                            WorkflowStage.CLOSED_OPT_OUT.value,
                            WorkflowStage.CLOSED_POLITE.value,
                            WorkflowStage.COMPLETED_RECOVERY.value,
                        )
                    ),
                )
                .values(
                    workflow_stage=WorkflowStage.ESCALATED.value,
                    status=ConversationStatus.AWAITING_OPERATOR.value,
                    handoff_reason="reconciliation_exhausted",
                    reminder_due_at=None,
                    next_reminder_at=None,
                    updated_at=now,
                )
            )
            await session.commit()

    async def run_once(
        self,
        *,
        limit: int = 25,
        tms_key_hash: str | None = None,
        operation_types: tuple[str, ...] | None = None,
    ) -> DispatchCycleResult:
        """Discover and process one bounded batch of unfinished durable operations."""
        now = self._effective_now()
        async with self._session_factory() as session:
            candidates = await discover_unfinished_operations(
                session,
                now=now,
                stale_in_progress_seconds=self._stale_in_progress_seconds,
                max_attempts=self._max_attempts,
                tms_key_hash=tms_key_hash,
                operation_types=operation_types,
                limit=limit,
            )
            pairs = [(op.tms_key_hash, op.id) for op in candidates]

        dispatched = 0
        reconciled = 0
        skipped = 0
        failed = 0
        for op_tenant_hash, op_id in pairs:
            try:
                outcome = await self.dispatch_operation(
                    tms_key_hash=op_tenant_hash,
                    operation_id=op_id,
                    priority=RequestPriority.BACKGROUND,
                    operation_types=operation_types,
                )
                if outcome == "dispatched":
                    dispatched += 1
                elif outcome == "reconciled":
                    reconciled += 1
                else:
                    skipped += 1
            except Exception:
                failed += 1
                logger.exception(
                    "Unhandled error dispatching TMS op_id=%s tenant=%s",
                    op_id,
                    op_tenant_hash[:8],
                )

        return DispatchCycleResult(
            discovered=len(pairs),
            dispatched=dispatched,
            reconciled=reconciled,
            skipped=skipped,
            failed=failed,
        )

    async def run_forever(
        self,
        *,
        interval_seconds: float = 15.0,
        stop_event: asyncio.Event,
        limit: int = 25,
    ) -> None:
        """Periodically sweep unfinished TMS operations until stop_event is set."""
        while not stop_event.is_set():
            try:
                await self.run_once(limit=limit)
            except Exception:
                logger.exception("TMS operation dispatcher sweep failed")
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
            except asyncio.TimeoutError:
                continue
