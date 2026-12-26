"""Explicit, controlled recovery activation queue separated from NDR ingestion.

Safety invariants:
- Importing NDRs (backfill or polling) NEVER calls this service.
- Automated contact is disabled by default (`automated_contact_enabled=False`)
  and governed by durable PostgreSQL kill switches (`automation_controls`).
- Global kill switch always overrides tenant-level controls.
- Fetches fresh `GET /v1/shipments/{awb}` BEFORE deciding eligibility, syncing
  monotonic `opted_out` so stale local snapshots never trigger outreach.
- Enforces age cutoff, RTO/delivery state, cross-shipment opt-out, active
  recovery activity, human takeover, duplicate conversation prevention, and
  IST-day tenant/global contact limits.
- Records every activation, skip, and rejection reason with zero PII.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import logging
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.features.automation.models import (
    AutomationControl,
    AutomationJobRun,
    RecoveryActivationDecision,
)
from app.features.conversations.message_crypto import encrypt_message_content
from app.features.conversations.models import Conversation
from app.features.conversations.repository import (
    create_or_get_conversation,
    insert_message,
)
from app.features.conversations.service import (
    ConversationService,
    build_safe_message_preview,
)
from app.features.conversations.state_machine import (
    ConversationLanguage,
    ConversationStatus,
    MessageDeliveryState,
    MessageSenderRole,
)
from app.features.ndr.models import NdrCase, Shipment
from app.features.recovery.models import TmsOperation
from app.features.recovery.repository import is_customer_opted_out
from app.features.recovery.rules import IST_ZONE
from app.features.recovery.state_machine import OperationStatus
from app.integrations.dellivery_tms import DelliveryTMSClient, DelliveryTMSError
from app.shared.dependencies import TenantContext
from app.shared.enums import RequestPriority
from app.shared.security import validate_payment_link

logger = logging.getLogger(__name__)

GLOBAL_CONTROL_SCOPE = "global"
_BLOCKING_OP_STATUSES: tuple[str, ...] = (
    OperationStatus.PENDING.value,
    OperationStatus.IN_PROGRESS.value,
    OperationStatus.UNKNOWN_PENDING_RECONCILIATION.value,
    OperationStatus.RECONCILING.value,
    OperationStatus.SUCCEEDED.value,
)
_INITIAL_OUTREACH_TEMPLATES: dict[str, str] = {
    "en": (
        "Hi, we noticed the delivery attempt for your parcel could not be completed. "
        "Please reply here to reschedule delivery, update your address, or switch to prepaid. "
        "Reply STOP to opt out."
    ),
    "hi": (
        "नमस्ते, आपके पार्सल की डिलीवरी नहीं हो सकी। "
        "डिलीवरी दोबारा शेड्यूल करने, पता बदलने या प्रीपेड में बदलने के लिए यहाँ जवाब दें। "
        "मैसेज बंद करने के लिए STOP लिखें।"
    ),
    "hinglish": (
        "Hi, aapke parcel ki delivery attempt complete nahi ho saki. "
        "Reattempt schedule karne, address update karne ya prepaid switch karne ke liye yahan reply karein. "
        "Opt out ke liye STOP likhein."
    ),
    "ta": (
        "வணக்கம், உங்கள் பார்சல் டெலிவரி முயற்சி நிறைவடையவில்லை. "
        "மீண்டும் டெலிவரி செய்ய, முகவரி மாற்ற அல்லது ப்ரீபெய்டிற்கு மாற்ற இங்கே பதில் அளிக்கவும். "
        "தவிர்க்க STOP என அனுப்பவும்."
    ),
}


@dataclass(frozen=True)
class ActivationBatchResult:
    """Aggregate summary of a controlled recovery activation run (no PII)."""

    evaluated: int = 0
    activated: int = 0
    skipped: int = 0
    rejected: int = 0
    kill_switch_blocked: bool = False
    reason_counts: dict[str, int] = field(default_factory=dict)


def _tenant_scope(tms_key_hash: str) -> str:
    return f"tenant:{tms_key_hash}"


def _ist_day_start_utc(now_utc: datetime) -> datetime:
    ist_dt = now_utc.astimezone(IST_ZONE)
    start_ist = ist_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    return start_ist.astimezone(timezone.utc)


def compute_next_reminder_due_ist(
    now_utc: datetime,
    *,
    delay_minutes: int,
    quiet_start_hour_ist: int,
    quiet_end_hour_ist: int,
) -> datetime:
    """Schedule due reminder in Asia/Kolkata respecting quiet hours."""
    candidate_ist = now_utc.astimezone(IST_ZONE) + timedelta(minutes=delay_minutes)
    if candidate_ist.hour < quiet_start_hour_ist:
        candidate_ist = candidate_ist.replace(
            hour=quiet_start_hour_ist, minute=0, second=0, microsecond=0
        )
    elif candidate_ist.hour >= quiet_end_hour_ist:
        next_day = candidate_ist + timedelta(days=1)
        candidate_ist = next_day.replace(
            hour=quiet_start_hour_ist, minute=0, second=0, microsecond=0
        )
    return candidate_ist.astimezone(timezone.utc)


async def set_automated_contact_paused(
    session: AsyncSession,
    *,
    paused: bool,
    tms_key_hash: str | None = None,
    reason: str | None = None,
    updated_by: str | None = None,
    now: datetime | None = None,
) -> AutomationControl:
    """Persist durable global or tenant kill-switch state in PostgreSQL."""
    scope_key = GLOBAL_CONTROL_SCOPE if tms_key_hash is None else _tenant_scope(tms_key_hash)
    effective_now = now or datetime.now(timezone.utc)
    stmt = (
        pg_insert(AutomationControl)
        .values(
            scope_key=scope_key,
            tms_key_hash=tms_key_hash,
            automated_contact_paused=paused,
            pause_reason=(reason[:160] if reason else None),
            updated_by=(updated_by[:120] if updated_by else None),
            updated_at=effective_now,
        )
        .on_conflict_do_update(
            index_elements=["scope_key"],
            set_={
                "automated_contact_paused": paused,
                "pause_reason": (reason[:160] if reason else None),
                "updated_by": (updated_by[:120] if updated_by else None),
                "updated_at": effective_now,
            },
        )
        .returning(AutomationControl)
    )
    control = (await session.execute(stmt)).scalar_one()
    await session.commit()
    return control


async def check_automated_contact_allowed(
    session: AsyncSession,
    *,
    tms_key_hash: str,
    settings: Settings,
) -> tuple[bool, str | None]:
    """Evaluate durable global/tenant kill switch + config opt-in default."""
    rows = list(
        (
            await session.execute(
                select(AutomationControl).where(
                    AutomationControl.scope_key.in_(
                        (GLOBAL_CONTROL_SCOPE, _tenant_scope(tms_key_hash))
                    )
                )
            )
        )
        .scalars()
        .all()
    )
    by_scope = {r.scope_key: r for r in rows}
    global_ctrl = by_scope.get(GLOBAL_CONTROL_SCOPE)
    tenant_ctrl = by_scope.get(_tenant_scope(tms_key_hash))

    if global_ctrl is not None and global_ctrl.automated_contact_paused:
        return False, "kill_switch_global"
    if tenant_ctrl is not None and tenant_ctrl.automated_contact_paused:
        return False, "kill_switch_tenant"
    if (
        global_ctrl is None
        and tenant_ctrl is None
        and not settings.automated_contact_enabled
    ):
        return False, "kill_switch_default_off"
    if (
        global_ctrl is not None
        and not global_ctrl.automated_contact_paused
        and tenant_ctrl is None
    ):
        return True, None
    if tenant_ctrl is not None and not tenant_ctrl.automated_contact_paused:
        return True, None
    return settings.automated_contact_enabled, (
        None if settings.automated_contact_enabled else "kill_switch_default_off"
    )


async def count_daily_activations(
    session: AsyncSession,
    *,
    tms_key_hash: str | None,
    now_utc: datetime,
) -> int:
    day_start = _ist_day_start_utc(now_utc)
    conditions = [
        RecoveryActivationDecision.decision == "activated",
        RecoveryActivationDecision.decided_at >= day_start,
    ]
    if tms_key_hash is not None:
        conditions.append(RecoveryActivationDecision.tms_key_hash == tms_key_hash)
    return int(
        (
            await session.execute(
                select(func.count())
                .select_from(RecoveryActivationDecision)
                .where(*conditions)
            )
        ).scalar_one()
    )


class RecoveryActivationService:
    """Controlled activation engine converting eligible NDRs into customer chats."""

    def __init__(
        self,
        *,
        settings: Settings,
        conversation_service: ConversationService | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._settings = settings
        self._conv_service = conversation_service or ConversationService(settings=settings)
        self._now_fn = now_fn

    def _now(self) -> datetime:
        if self._now_fn is not None:
            dt = self._now_fn()
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc)

    async def _record_decision(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        ndr_case_id: UUID,
        shipment_id: UUID,
        decision: str,
        reason_code: str,
        source: str,
        ndr_age_hours: int | None,
        conversation_id: UUID | None = None,
        reason_detail: str | None = None,
        now: datetime,
    ) -> None:
        session.add(
            RecoveryActivationDecision(
                tms_key_hash=tms_key_hash,
                ndr_case_id=ndr_case_id,
                shipment_id=shipment_id,
                conversation_id=conversation_id,
                decision=decision,
                reason_code=reason_code,
                reason_detail=(reason_detail[:255] if reason_detail else None),
                source=source,
                ndr_age_hours=ndr_age_hours,
                decided_at=now,
            )
        )
        await session.commit()

    async def activate_eligible_ndrs(
        self,
        session: AsyncSession,
        *,
        tenant: TenantContext,
        tms_client: DelliveryTMSClient,
        max_items: int = 20,
        source: str = "manual_activation",
        send_initial_message: bool = True,
    ) -> ActivationBatchResult:
        """Evaluate open NDRs against fresh TMS state and activate eligible ones only."""
        if max_items < 1 or max_items > 100:
            raise ValueError("max_items must be between 1 and 100")

        now = self._now()
        reason_counts: dict[str, int] = {}

        def _bump(code: str) -> None:
            reason_counts[code] = reason_counts.get(code, 0) + 1

        allowed, kill_reason = await check_automated_contact_allowed(
            session, tms_key_hash=tenant.tms_key_hash, settings=self._settings
        )
        if not allowed:
            code = kill_reason or "kill_switch_active"
            _bump(code)
            session.add(
                AutomationJobRun(
                    tms_key_hash=tenant.tms_key_hash,
                    job_type="recovery_activation",
                    status="stopped",
                    processed_count=0,
                    succeeded_count=0,
                    skipped_count=0,
                    failed_count=0,
                    summary_metadata={"reason_code": code, "source": source},
                    started_at=now,
                    completed_at=now,
                )
            )
            await session.commit()
            return ActivationBatchResult(
                kill_switch_blocked=True,
                reason_counts=reason_counts,
            )

        candidates = list(
            (
                await session.execute(
                    select(NdrCase, Shipment)
                    .join(
                        Shipment,
                        (Shipment.tms_key_hash == NdrCase.tms_key_hash)
                        & (Shipment.id == NdrCase.shipment_id),
                    )
                    .where(
                        NdrCase.tms_key_hash == tenant.tms_key_hash,
                        NdrCase.ndr_status == "open",
                    )
                    .order_by(NdrCase.attempted_at.desc(), NdrCase.id.asc())
                    .limit(max_items)
                )
            ).all()
        )

        # Snapshot primitive attributes before committing/releasing DB transaction
        cand_items = [
            (
                case.id,
                case.shipment_id,
                case.awb,
                case.attempted_at,
                case.preferred_language,
                ship.customer_phone_hash,
            )
            for case, ship in candidates
        ]
        await session.commit()

        evaluated = 0
        activated = 0
        skipped = 0
        rejected = 0

        for case_id, shipment_id, awb, attempted_at, pref_lang, phone_hash in cand_items:
            evaluated += 1
            case_now = self._now()
            att_utc = (
                attempted_at
                if attempted_at.tzinfo is not None
                else attempted_at.replace(tzinfo=timezone.utc)
            )
            age_hours = max(0, int((case_now - att_utc).total_seconds() // 3600))

            # 1. Re-check kill switch per item so mid-batch pause stops immediately
            still_allowed, ks_reason = await check_automated_contact_allowed(
                session, tms_key_hash=tenant.tms_key_hash, settings=self._settings
            )
            if not still_allowed:
                code = ks_reason or "kill_switch_active"
                skipped += 1
                _bump(code)
                await self._record_decision(
                    session,
                    tms_key_hash=tenant.tms_key_hash,
                    ndr_case_id=case_id,
                    shipment_id=shipment_id,
                    decision="skipped",
                    reason_code=code,
                    source=source,
                    ndr_age_hours=age_hours,
                    now=case_now,
                )
                return ActivationBatchResult(
                    evaluated=evaluated,
                    activated=activated,
                    skipped=skipped,
                    rejected=rejected,
                    kill_switch_blocked=True,
                    reason_counts=reason_counts,
                )

            # 2. Historical NDR age restriction (before spending TMS GET quota)
            if (case_now - att_utc) > timedelta(hours=self._settings.max_ndr_age_hours):
                rejected += 1
                _bump("stale_ndr")
                await self._record_decision(
                    session,
                    tms_key_hash=tenant.tms_key_hash,
                    ndr_case_id=case_id,
                    shipment_id=shipment_id,
                    decision="rejected",
                    reason_code="stale_ndr",
                    reason_detail=f"age_hours={age_hours} exceeds max={self._settings.max_ndr_age_hours}",
                    source=source,
                    ndr_age_hours=age_hours,
                    now=case_now,
                )
                continue

            # 3. Skip already activated cases or existing conversations (prevents duplicates)
            existing_conv = (
                await session.execute(
                    select(Conversation).where(
                        Conversation.tms_key_hash == tenant.tms_key_hash,
                        or_(
                            Conversation.ndr_case_id == case_id,
                            (Conversation.shipment_id == shipment_id)
                            & (Conversation.human_takeover.is_(True)),
                        ),
                    )
                )
            ).scalars().first()
            if existing_conv is not None:
                code = (
                    "human_takeover"
                    if existing_conv.human_takeover
                    else "conversation_exists"
                )
                skipped += 1
                _bump(code)
                await self._record_decision(
                    session,
                    tms_key_hash=tenant.tms_key_hash,
                    ndr_case_id=case_id,
                    shipment_id=shipment_id,
                    conversation_id=existing_conv.id,
                    decision="skipped",
                    reason_code=code,
                    source=source,
                    ndr_age_hours=age_hours,
                    now=case_now,
                )
                continue

            # 4. Daily IST contact limits (tenant & global)
            tenant_count = await count_daily_activations(
                session, tms_key_hash=tenant.tms_key_hash, now_utc=case_now
            )
            if tenant_count >= self._settings.max_contacts_per_tenant_per_day:
                skipped += 1
                _bump("tenant_contact_limit")
                await self._record_decision(
                    session,
                    tms_key_hash=tenant.tms_key_hash,
                    ndr_case_id=case_id,
                    shipment_id=shipment_id,
                    decision="skipped",
                    reason_code="tenant_contact_limit",
                    source=source,
                    ndr_age_hours=age_hours,
                    now=case_now,
                )
                continue

            global_count = await count_daily_activations(
                session, tms_key_hash=None, now_utc=case_now
            )
            if global_count >= self._settings.max_contacts_global_per_day:
                skipped += 1
                _bump("global_contact_limit")
                await self._record_decision(
                    session,
                    tms_key_hash=tenant.tms_key_hash,
                    ndr_case_id=case_id,
                    shipment_id=shipment_id,
                    decision="skipped",
                    reason_code="global_contact_limit",
                    source=source,
                    ndr_age_hours=age_hours,
                    now=case_now,
                )
                continue

            await session.commit()

            # 5. Fetch authoritative fresh shipment state OUTSIDE DB locks
            try:
                fresh = await tms_client.get_shipment(
                    awb,
                    api_key=tenant.raw_api_key,
                    priority=RequestPriority.LIVE,
                )
            except DelliveryTMSError:
                skipped += 1
                _bump("fresh_fetch_failed")
                await self._record_decision(
                    session,
                    tms_key_hash=tenant.tms_key_hash,
                    ndr_case_id=case_id,
                    shipment_id=shipment_id,
                    decision="skipped",
                    reason_code="fresh_fetch_failed",
                    source=source,
                    ndr_age_hours=age_hours,
                    now=self._now(),
                )
                continue

            # Persist refreshed shipment state with monotonic opt-out preservation
            ship_locked = (
                await session.execute(
                    select(Shipment)
                    .where(
                        Shipment.tms_key_hash == tenant.tms_key_hash,
                        Shipment.id == shipment_id,
                    )
                    .with_for_update()
                )
            ).scalar_one()
            ship_locked.delivery_status = fresh.status
            ship_locked.payment_mode = fresh.payment_mode
            if fresh.cod_amount is not None:
                ship_locked.cod_amount = fresh.cod_amount
            ship_locked.opted_out = bool(ship_locked.opted_out or fresh.opted_out)
            if fresh.payment_link is not None:
                try:
                    ship_locked.payment_link = validate_payment_link(fresh.payment_link)
                except ValueError:
                    pass
            ship_locked.last_synced_at = self._now()
            await session.flush()

            # 6. Authoritative eligibility checks against fresh state
            globally_opted_out = await is_customer_opted_out(
                session,
                tms_key_hash=tenant.tms_key_hash,
                customer_phone_hash=phone_hash,
            )
            if ship_locked.opted_out or globally_opted_out:
                code = "opted_out" if ship_locked.opted_out else "cross_shipment_opt_out"
                rejected += 1
                _bump(code)
                await self._record_decision(
                    session,
                    tms_key_hash=tenant.tms_key_hash,
                    ndr_case_id=case_id,
                    shipment_id=shipment_id,
                    decision="rejected",
                    reason_code=code,
                    source=source,
                    ndr_age_hours=age_hours,
                    now=self._now(),
                )
                continue

            if fresh.status == "RTO_CONFIRMED":
                rejected += 1
                _bump("rto_confirmed")
                await self._record_decision(
                    session,
                    tms_key_hash=tenant.tms_key_hash,
                    ndr_case_id=case_id,
                    shipment_id=shipment_id,
                    decision="rejected",
                    reason_code="rto_confirmed",
                    source=source,
                    ndr_age_hours=age_hours,
                    now=self._now(),
                )
                continue

            if fresh.status != "NDR":
                rejected += 1
                _bump("shipment_not_ndr")
                await self._record_decision(
                    session,
                    tms_key_hash=tenant.tms_key_hash,
                    ndr_case_id=case_id,
                    shipment_id=shipment_id,
                    decision="rejected",
                    reason_code="shipment_not_ndr",
                    reason_detail=f"fresh_status={fresh.status[:32]}",
                    source=source,
                    ndr_age_hours=age_hours,
                    now=self._now(),
                )
                continue

            existing_op = (
                await session.execute(
                    select(TmsOperation.id).where(
                        TmsOperation.tms_key_hash == tenant.tms_key_hash,
                        TmsOperation.awb == awb,
                        TmsOperation.status.in_(_BLOCKING_OP_STATUSES),
                    )
                )
            ).scalars().first()
            if existing_op is not None:
                skipped += 1
                _bump("active_recovery_exists")
                await self._record_decision(
                    session,
                    tms_key_hash=tenant.tms_key_hash,
                    ndr_case_id=case_id,
                    shipment_id=shipment_id,
                    decision="skipped",
                    reason_code="active_recovery_exists",
                    source=source,
                    ndr_age_hours=age_hours,
                    now=self._now(),
                )
                continue

            # 7. Atomically record activation + create 1:1 conversation + schedule 1 reminder
            act_now = self._now()
            lang_val = (
                pref_lang
                if pref_lang in ("en", "hi", "hinglish", "ta")
                else ConversationLanguage.EN.value
            )
            conv, created_conv = await create_or_get_conversation(
                session,
                tms_key_hash=tenant.tms_key_hash,
                ndr_case_id=case_id,
                shipment_id=shipment_id,
                awb=awb,
                preferred_language=lang_val,
                status=ConversationStatus.AWAITING_CUSTOMER.value,
            )
            if not created_conv:
                skipped += 1
                _bump("conversation_exists")
                await session.rollback()
                await self._record_decision(
                    session,
                    tms_key_hash=tenant.tms_key_hash,
                    ndr_case_id=case_id,
                    shipment_id=shipment_id,
                    conversation_id=conv.id,
                    decision="skipped",
                    reason_code="conversation_exists",
                    source=source,
                    ndr_age_hours=age_hours,
                    now=act_now,
                )
                continue

            reminder_due = compute_next_reminder_due_ist(
                act_now,
                delay_minutes=self._settings.reminder_delay_minutes,
                quiet_start_hour_ist=self._settings.reminder_quiet_start_hour_ist,
                quiet_end_hour_ist=self._settings.reminder_quiet_end_hour_ist,
            )
            conv.reminder_due_at = reminder_due
            conv.next_reminder_at = reminder_due
            conv.updated_at = act_now

            session.add(
                RecoveryActivationDecision(
                    tms_key_hash=tenant.tms_key_hash,
                    ndr_case_id=case_id,
                    shipment_id=shipment_id,
                    conversation_id=conv.id,
                    decision="activated",
                    reason_code="eligible",
                    source=source,
                    ndr_age_hours=age_hours,
                    decided_at=act_now,
                )
            )
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                skipped += 1
                _bump("duplicate_activation")
                continue

            # Issue short-lived customer session token (hashed at rest, never logged raw)
            await self._conv_service.issue_customer_session_token(
                session,
                tms_key_hash=tenant.tms_key_hash,
                conversation_id=conv.id,
                ttl_seconds=self._settings.customer_session_ttl_seconds,
            )
            if send_initial_message:
                outreach_text = _INITIAL_OUTREACH_TEMPLATES[lang_val]
                encrypted_outreach = encrypt_message_content(
                    outreach_text,
                    tms_key_hash=tenant.tms_key_hash,
                    conversation_id=conv.id,
                    sender_role=MessageSenderRole.ASSISTANT.value,
                    settings=self._settings,
                )
                msg, _ = await insert_message(
                    session,
                    tms_key_hash=tenant.tms_key_hash,
                    conversation_id=conv.id,
                    sender_role=MessageSenderRole.ASSISTANT.value,
                    content=encrypted_outreach,
                    language=lang_val,
                    delivery_state=MessageDeliveryState.PERSISTED.value,
                    idempotency_key=f"activation:{case_id}",
                )
                conv.last_message_at = msg.created_at
                conv.last_message_preview = build_safe_message_preview(outreach_text)
                conv.updated_at = act_now
                await session.commit()

            activated += 1
            _bump("eligible")

        done_now = self._now()
        session.add(
            AutomationJobRun(
                tms_key_hash=tenant.tms_key_hash,
                job_type="recovery_activation",
                status="completed",
                processed_count=evaluated,
                succeeded_count=activated,
                skipped_count=skipped,
                failed_count=rejected,
                summary_metadata={"source": source, "reason_counts": reason_counts},
                started_at=now,
                completed_at=done_now,
            )
        )
        await session.commit()
        return ActivationBatchResult(
            evaluated=evaluated,
            activated=activated,
            skipped=skipped,
            rejected=rejected,
            kill_switch_blocked=False,
            reason_counts=reason_counts,
        )
