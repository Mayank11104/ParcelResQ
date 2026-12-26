"""Durable single-bounded reminder scheduler and human-handoff escalator.

Safety invariants:
- At most ONE reminder per conversation (`reminder_seq = 1` UNIQUE constraint in
  `conversation_reminder_attempts` + `conversations.reminder_count <= 1`).
- Uses `Asia/Kolkata` (`IST_ZONE`) consistently for quiet hours and daily caps.
- Re-checks kill switch, opt-out (shipment + cross-shipment phone hash),
  resolution, customer response, human takeover, and active customer token
  inside a short `FOR UPDATE` transaction right before persisting the reminder.
- Encrypts reminder messages using `MESSAGE_ENCRYPTION_KEY` (fails closed).
- Cancels scheduled reminders immediately after response, STOP, resolution, or takeover.
- Escalates unanswered post-reminder conversations cleanly to human operators.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.features.automation.models import (
    AutomationJobRun,
    ConversationReminderAttempt,
)
from app.features.automation.recovery_queue import (
    check_automated_contact_allowed,
    count_daily_activations,
)
from app.features.conversations.message_crypto import (
    MessageEncryptionError,
    MessageKeyMissingError,
    encrypt_message_content,
)
from app.features.conversations.models import (
    Conversation,
    ConversationMessage,
)
from app.features.conversations.repository import (
    get_tenant_shipment_for_conversation,
    insert_message,
)
from app.features.conversations.service import build_safe_message_preview
from app.features.conversations.state_machine import (
    ConversationStatus,
    MessageDeliveryState,
    MessageSenderRole,
    WorkflowStage,
)
from app.features.recovery.repository import is_customer_opted_out
from app.features.recovery.rules import IST_ZONE

logger = logging.getLogger(__name__)

_TERMINAL_OR_HOLD_STAGES: tuple[str, ...] = (
    WorkflowStage.CLOSED_OPT_OUT.value,
    WorkflowStage.CLOSED_POLITE.value,
    WorkflowStage.COMPLETED_RECOVERY.value,
    WorkflowStage.ESCALATED.value,
)
_REMINDER_TEMPLATES: dict[str, str] = {
    "en": (
        "Friendly reminder: we are still waiting on your preference for your parcel delivery. "
        "Reply here to reschedule, update address, or switch to prepaid. Reply STOP to opt out."
    ),
    "hi": (
        "रिमाइंडर: हम आपके पार्सल डिलीवरी के लिए आपके जवाब का इंतज़ार कर रहे हैं। "
        "दोबारा शेड्यूल, पता बदलने या प्रीपेड के लिए जवाब दें। बंद करने के लिए STOP लिखें।"
    ),
    "hinglish": (
        "Reminder: hum aapke parcel delivery preference ka wait kar rahe hain. "
        "Reschedule, address update ya prepaid ke liye reply karein. Band karne ke liye STOP likhein."
    ),
    "ta": (
        "நினைவூட்டல்: உங்கள் பார்சல் டெலிவரி குறித்த பதிலுக்காக காத்திருக்கிறோம். "
        "தொடர பதில் அளிக்கவும். தவிர்க்க STOP என அனுப்பவும்."
    ),
}


@dataclass(frozen=True)
class ReminderSweepResult:
    """Aggregate summary from a single durable reminder sweep (no PII)."""

    discovered: int = 0
    sent: int = 0
    cancelled: int = 0
    suppressed: int = 0
    escalated: int = 0
    failed: int = 0


def _is_within_ist_quiet_window(
    now_utc: datetime, *, start_hour_ist: int, end_hour_ist: int
) -> bool:
    hour_ist = now_utc.astimezone(IST_ZONE).hour
    return start_hour_ist <= hour_ist < end_hour_ist


class DurableReminderWorker:
    """PostgreSQL-backed single-process reminder worker (--workers 1 model)."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._now_fn = now_fn

    def _now(self) -> datetime:
        if self._now_fn is not None:
            dt = self._now_fn()
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc)

    async def _upsert_cancelled_attempt(
        self,
        session: AsyncSession,
        *,
        conv: Conversation,
        scheduled_for: datetime,
        reason: str,
        status: str = "cancelled",
        now: datetime,
    ) -> None:
        stmt = (
            pg_insert(ConversationReminderAttempt)
            .values(
                tms_key_hash=conv.tms_key_hash,
                conversation_id=conv.id,
                reminder_seq=1,
                scheduled_for=scheduled_for,
                status=status,
                attempt_count=0,
                cancel_reason=reason[:64],
                completed_at=now,
                updated_at=now,
            )
            .on_conflict_do_update(
                constraint="uq_reminder_attempts_tenant_conv_seq",
                set_={
                    "status": status,
                    "cancel_reason": reason[:64],
                    "completed_at": now,
                    "updated_at": now,
                },
                where=(ConversationReminderAttempt.status.in_(("scheduled", "processing"))),
            )
        )
        await session.execute(stmt)

    async def _has_customer_replied(
        self, session: AsyncSession, *, conv: Conversation
    ) -> bool:
        count = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(ConversationMessage)
                    .where(
                        ConversationMessage.tms_key_hash == conv.tms_key_hash,
                        ConversationMessage.conversation_id == conv.id,
                        ConversationMessage.sender_role == MessageSenderRole.CUSTOMER.value,
                    )
                )
            ).scalar_one()
        )
        return count > 0

    async def run_once(
        self,
        *,
        tms_key_hash: str | None = None,
        limit: int = 25,
    ) -> ReminderSweepResult:
        """Process due reminders and unanswered post-reminder human handoffs."""
        now = self._now()
        started_at = now
        in_send_hours = _is_within_ist_quiet_window(
            now,
            start_hour_ist=self._settings.reminder_quiet_start_hour_ist,
            end_hour_ist=self._settings.reminder_quiet_end_hour_ist,
        )

        # 1. Discover due reminder rows (seq=1)
        async with self._session_factory() as session:
            conds = [
                Conversation.reminder_count == 0,
                Conversation.reminder_due_at.is_not(None),
                Conversation.reminder_due_at <= now,
            ]
            if tms_key_hash is not None:
                conds.append(Conversation.tms_key_hash == tms_key_hash)
            due_ids = list(
                (
                    await session.execute(
                        select(Conversation.tms_key_hash, Conversation.id)
                        .where(*conds)
                        .order_by(Conversation.reminder_due_at.asc(), Conversation.id.asc())
                        .limit(limit)
                    )
                ).all()
            )

        sent = 0
        cancelled = 0
        suppressed = 0
        failed = 0

        for tenant_hash, conv_id in due_ids:
            async with self._session_factory() as session:
                conv = (
                    await session.execute(
                        select(Conversation)
                        .where(
                            Conversation.tms_key_hash == tenant_hash,
                            Conversation.id == conv_id,
                        )
                        .with_for_update()
                        .execution_options(populate_existing=True)
                    )
                ).scalar_one_or_none()
                if conv is None or conv.reminder_count >= 1 or conv.reminder_due_at is None:
                    await session.rollback()
                    continue

                scheduled_for = conv.reminder_due_at
                shipment, _ = await get_tenant_shipment_for_conversation(
                    session, tms_key_hash=tenant_hash, conversation=conv
                )
                globally_opted_out = (
                    await is_customer_opted_out(
                        session,
                        tms_key_hash=tenant_hash,
                        customer_phone_hash=shipment.customer_phone_hash,
                    )
                    if shipment is not None
                    else False
                )

                # Hard cancellations first (checked even outside quiet hours)
                cancel_reason: str | None = None
                if conv.workflow_stage == WorkflowStage.CLOSED_OPT_OUT.value or (
                    shipment is not None and shipment.opted_out
                ) or globally_opted_out:
                    cancel_reason = "stop_opt_out"
                elif conv.status == ConversationStatus.RESOLVED.value or conv.workflow_stage in _TERMINAL_OR_HOLD_STAGES:
                    cancel_reason = "resolved" if conv.status == ConversationStatus.RESOLVED.value else "workflow_closed"
                elif conv.human_takeover:
                    cancel_reason = "human_takeover"
                elif await self._has_customer_replied(session, conv=conv):
                    cancel_reason = "customer_responded"

                if cancel_reason is not None:
                    conv.reminder_due_at = None
                    conv.next_reminder_at = None
                    conv.updated_at = now
                    await self._upsert_cancelled_attempt(
                        session,
                        conv=conv,
                        scheduled_for=scheduled_for,
                        reason=cancel_reason,
                        status="cancelled",
                        now=now,
                    )
                    await session.commit()
                    cancelled += 1
                    continue

                # Quiet hours deferral (Asia/Kolkata): leave scheduled until allowed window
                if not in_send_hours:
                    await session.rollback()
                    continue

                # Kill switch check
                allowed, ks_reason = await check_automated_contact_allowed(
                    session, tms_key_hash=tenant_hash, settings=self._settings
                )
                if not allowed:
                    await self._upsert_cancelled_attempt(
                        session,
                        conv=conv,
                        scheduled_for=scheduled_for,
                        reason=ks_reason or "kill_switch_active",
                        status="suppressed",
                        now=now,
                    )
                    await session.commit()
                    suppressed += 1
                    continue

                # Token validity check (never send reminder to expired/missing token)
                tok_exp = conv.customer_token_expires_at
                if tok_exp is not None and tok_exp.tzinfo is None:
                    tok_exp = tok_exp.replace(tzinfo=timezone.utc)
                if not conv.customer_token_hash or tok_exp is None or tok_exp <= now:
                    conv.reminder_due_at = None
                    conv.next_reminder_at = None
                    conv.updated_at = now
                    await self._upsert_cancelled_attempt(
                        session,
                        conv=conv,
                        scheduled_for=scheduled_for,
                        reason="token_invalid",
                        status="suppressed",
                        now=now,
                    )
                    await session.commit()
                    suppressed += 1
                    continue

                # Contact limit check (shared IST day limits)
                tenant_count = await count_daily_activations(
                    session, tms_key_hash=tenant_hash, now_utc=now
                )
                if tenant_count >= self._settings.max_contacts_per_tenant_per_day:
                    await session.rollback()
                    suppressed += 1
                    continue

                # Atomic single-reminder attempt claim (uq_reminder_attempts_tenant_conv_seq)
                claim_stmt = (
                    pg_insert(ConversationReminderAttempt)
                    .values(
                        tms_key_hash=tenant_hash,
                        conversation_id=conv.id,
                        reminder_seq=1,
                        scheduled_for=scheduled_for,
                        status="processing",
                        attempt_count=1,
                        updated_at=now,
                    )
                    .on_conflict_do_update(
                        constraint="uq_reminder_attempts_tenant_conv_seq",
                        set_={
                            "status": "processing",
                            "attempt_count": ConversationReminderAttempt.attempt_count + 1,
                            "updated_at": now,
                        },
                        where=(ConversationReminderAttempt.status.in_(("scheduled", "suppressed"))),
                    )
                    .returning(ConversationReminderAttempt)
                )
                attempt = (await session.execute(claim_stmt)).scalar_one_or_none()
                if attempt is None:
                    await session.rollback()
                    continue

                lang = (
                    conv.preferred_language
                    if conv.preferred_language in _REMINDER_TEMPLATES
                    else "en"
                )
                plaintext = _REMINDER_TEMPLATES[lang]
                try:
                    encrypted = encrypt_message_content(
                        plaintext,
                        tms_key_hash=tenant_hash,
                        conversation_id=conv.id,
                        sender_role=MessageSenderRole.ASSISTANT.value,
                        settings=self._settings,
                    )
                except (MessageKeyMissingError, MessageEncryptionError):
                    attempt.status = "failed"
                    attempt.cancel_reason = "encryption_unavailable"
                    attempt.completed_at = now
                    attempt.updated_at = now
                    await session.commit()
                    failed += 1
                    continue

                msg, _ = await insert_message(
                    session,
                    tms_key_hash=tenant_hash,
                    conversation_id=conv.id,
                    sender_role=MessageSenderRole.ASSISTANT.value,
                    content=encrypted,
                    language=lang,
                    delivery_state=MessageDeliveryState.PERSISTED.value,
                    idempotency_key=f"reminder:{conv.id}:1",
                )
                conv.reminder_count = 1
                conv.reminder_sent_at = now
                conv.reminder_due_at = None
                conv.next_reminder_at = now + timedelta(
                    minutes=self._settings.reminder_handoff_after_minutes
                )
                conv.last_message_at = msg.created_at
                conv.last_message_preview = build_safe_message_preview(plaintext)
                conv.updated_at = now

                attempt.status = "sent"
                attempt.message_id = msg.id
                attempt.sent_at = now
                attempt.completed_at = now
                attempt.cancel_reason = None
                attempt.updated_at = now

                await session.commit()
                sent += 1

        # 2. Escalate unanswered conversations past post-reminder handoff window
        escalated = 0
        async with self._session_factory() as session:
            esc_conds = [
                Conversation.reminder_count == 1,
                Conversation.next_reminder_at.is_not(None),
                Conversation.next_reminder_at <= now,
                Conversation.status != ConversationStatus.RESOLVED.value,
                Conversation.human_takeover.is_(False),
                Conversation.workflow_stage.notin_(_TERMINAL_OR_HOLD_STAGES),
            ]
            if tms_key_hash is not None:
                esc_conds.append(Conversation.tms_key_hash == tms_key_hash)
            esc_rows = list(
                (
                    await session.execute(
                        select(Conversation)
                        .where(*esc_conds)
                        .with_for_update(skip_locked=True)
                        .limit(limit)
                    )
                )
                .scalars()
                .all()
            )
            for conv in esc_rows:
                replied = await self._has_customer_replied(session, conv=conv)
                conv.next_reminder_at = None
                if not replied:
                    conv.workflow_stage = WorkflowStage.ESCALATED.value
                    conv.status = ConversationStatus.AWAITING_OPERATOR.value
                    conv.handoff_reason = "reminder_unanswered_handoff"
                    escalated += 1
                conv.updated_at = now
            if esc_rows:
                await session.commit()

        done_at = self._now()
        async with self._session_factory() as session:
            session.add(
                AutomationJobRun(
                    tms_key_hash=tms_key_hash,
                    job_type="reminder_sweep",
                    status="partial" if failed > 0 and sent > 0 else ("failed" if failed > 0 else "completed"),
                    processed_count=len(due_ids),
                    succeeded_count=sent + escalated,
                    skipped_count=cancelled + suppressed,
                    failed_count=failed,
                    summary_metadata={
                        "sent": sent,
                        "cancelled": cancelled,
                        "suppressed": suppressed,
                        "escalated": escalated,
                    },
                    started_at=started_at,
                    completed_at=done_at,
                )
            )
            await session.commit()

        return ReminderSweepResult(
            discovered=len(due_ids),
            sent=sent,
            cancelled=cancelled,
            suppressed=suppressed,
            escalated=escalated,
            failed=failed,
        )

    async def run_forever(
        self,
        *,
        interval_seconds: float,
        stop_event: asyncio.Event,
    ) -> None:
        while not stop_event.is_set():
            try:
                await self.run_once()
            except Exception:
                logger.exception("Durable reminder sweep loop failed")
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
            except asyncio.TimeoutError:
                continue
