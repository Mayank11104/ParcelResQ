"""Restartable legacy plaintext encryption backfill & retention purge jobs.

Security guarantees:
- Validates `MESSAGE_ENCRYPTION_KEY` strictly before processing any row; stops
  safely (`status='stopped'`, zero silent skips, zero plaintext writes) if unset.
- Encrypts using exact `(tms_key_hash, conversation_id, sender_role)` AAD binding.
- Decrypts and verifies equality of every encrypted envelope BEFORE replacing
  the stored database value.
- Never logs or persists plaintext message bodies.
- Retention purge deletes ONLY `conversation_messages` belonging to resolved
  conversations older than `MESSAGE_RETENTION_DAYS` with `legal_hold IS FALSE`
  and not in active operational stages (`executing`, `awaiting_reconciliation`).
- Always preserves `tms_operations` and `customer_opt_outs`.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.features.automation.models import AutomationJobRun
from app.features.conversations.message_crypto import (
    ENVELOPE_PREFIX,
    MessageEncryptionError,
    MessageKeyMissingError,
    _resolve_active_key,
    decrypt_message_content,
    encrypt_message_content,
)
from app.features.conversations.models import (
    MAX_MESSAGE_CONTENT_LENGTH,
    Conversation,
    ConversationMessage,
)
from app.features.conversations.state_machine import (
    ConversationStatus,
    WorkflowStage,
)

logger = logging.getLogger(__name__)

_OPERATIONAL_HOLD_STAGES: tuple[str, ...] = (
    WorkflowStage.EXECUTING.value,
    WorkflowStage.AWAITING_RECONCILIATION.value,
)


@dataclass(frozen=True)
class MaintenanceJobResult:
    """Aggregate-only counts from encryption backfill or retention purge."""

    status: str  # completed | partial | stopped | failed
    processed: int = 0
    succeeded: int = 0
    skipped: int = 0
    failed: int = 0
    error_code: str | None = None


class MessageMaintenanceService:
    """Bounded, restartable message encryption migration and retention service."""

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

    async def backfill_encrypt_legacy_messages(
        self,
        *,
        batch_size: int | None = None,
        max_batches: int = 50,
        tms_key_hash: str | None = None,
    ) -> MaintenanceJobResult:
        """Encrypt legacy plaintext `conversation_messages` rows in bounded verified batches."""
        eff_batch = batch_size if batch_size is not None else self._settings.maintenance_batch_size
        if eff_batch < 1 or eff_batch > 500:
            raise ValueError("batch_size must be between 1 and 500")
        started_at = self._now()

        # Fail closed upfront if MESSAGE_ENCRYPTION_KEY is missing, invalid, or reused
        try:
            _resolve_active_key(settings=self._settings)
        except (MessageKeyMissingError, MessageEncryptionError) as exc:
            err_code = (
                "MESSAGE_KEY_MISSING"
                if isinstance(exc, MessageKeyMissingError)
                else "MESSAGE_KEY_INVALID"
            )
            async with self._session_factory() as session:
                session.add(
                    AutomationJobRun(
                        tms_key_hash=tms_key_hash,
                        job_type="message_encryption_backfill",
                        status="stopped",
                        error_code=err_code,
                        error_message="Encryption key unavailable or invalid; backfill stopped safely",
                        started_at=started_at,
                        completed_at=self._now(),
                    )
                )
                await session.commit()
            return MaintenanceJobResult(status="stopped", error_code=err_code)

        processed = 0
        succeeded = 0
        skipped = 0
        failed = 0
        failed_ids_seen: set[str] = set()
        prefix_pattern = f"{ENVELOPE_PREFIX}:%"

        for _ in range(max_batches):
            async with self._session_factory() as session:
                conds = [~ConversationMessage.content.like(prefix_pattern)]
                if tms_key_hash is not None:
                    conds.append(ConversationMessage.tms_key_hash == tms_key_hash)
                rows = list(
                    (
                        await session.execute(
                            select(ConversationMessage)
                            .where(*conds)
                            .order_by(ConversationMessage.id.asc())
                            .with_for_update(skip_locked=True)
                            .limit(eff_batch)
                        )
                    )
                    .scalars()
                    .all()
                )
                if not rows:
                    break

                made_progress = False
                for msg in rows:
                    msg_id_str = str(msg.id)
                    if msg_id_str in failed_ids_seen:
                        skipped += 1
                        continue
                    processed += 1
                    original_plaintext = msg.content
                    if len(original_plaintext) > MAX_MESSAGE_CONTENT_LENGTH:
                        failed += 1
                        failed_ids_seen.add(msg_id_str)
                        continue
                    try:
                        envelope = encrypt_message_content(
                            original_plaintext,
                            tms_key_hash=msg.tms_key_hash,
                            conversation_id=msg.conversation_id,
                            sender_role=msg.sender_role,
                            settings=self._settings,
                        )
                        # Mandatory round-trip integrity verification BEFORE overwriting
                        verified = decrypt_message_content(
                            envelope,
                            tms_key_hash=msg.tms_key_hash,
                            conversation_id=msg.conversation_id,
                            sender_role=msg.sender_role,
                            settings=self._settings,
                            allow_legacy_plaintext=False,
                        )
                        if verified.plaintext != original_plaintext or verified.is_legacy_plaintext:
                            raise MessageEncryptionError("Verification mismatch")
                        msg.content = envelope
                        msg.updated_at = self._now()
                        succeeded += 1
                        made_progress = True
                    except (MessageKeyMissingError, MessageEncryptionError):
                        failed += 1
                        failed_ids_seen.add(msg_id_str)

                await session.commit()
                if not made_progress:
                    break

        done_at = self._now()
        status = (
            "partial"
            if failed > 0 and succeeded > 0
            else ("failed" if failed > 0 else "completed")
        )
        async with self._session_factory() as session:
            session.add(
                AutomationJobRun(
                    tms_key_hash=tms_key_hash,
                    job_type="message_encryption_backfill",
                    status=status,
                    processed_count=processed,
                    succeeded_count=succeeded,
                    skipped_count=skipped,
                    failed_count=failed,
                    summary_metadata={
                        "batch_size": eff_batch,
                        "encrypted_verified": succeeded,
                    },
                    started_at=started_at,
                    completed_at=done_at,
                )
            )
            await session.commit()
        logger.info(
            "Message encryption backfill status=%s processed=%s succeeded=%s failed=%s",
            status,
            processed,
            succeeded,
            failed,
        )
        return MaintenanceJobResult(
            status=status,
            processed=processed,
            succeeded=succeeded,
            skipped=skipped,
            failed=failed,
        )

    async def purge_expired_messages(
        self,
        *,
        tms_key_hash: str | None = None,
        retention_days: int | None = None,
    ) -> MaintenanceJobResult:
        """Delete messages from expired resolved conversations respecting legal/op holds."""
        days = retention_days if retention_days is not None else self._settings.message_retention_days
        if days < 7:
            raise ValueError("retention_days must be >= 7")
        started_at = self._now()
        cutoff = started_at - timedelta(days=days)

        async with self._session_factory() as session:
            base_conds = [
                Conversation.status == ConversationStatus.RESOLVED.value,
                Conversation.resolved_at.is_not(None),
                Conversation.resolved_at <= cutoff,
            ]
            if tms_key_hash is not None:
                base_conds.append(Conversation.tms_key_hash == tms_key_hash)

            held_count = int(
                (
                    await session.execute(
                        select(func.count())
                        .select_from(Conversation)
                        .where(
                            *base_conds,
                            (Conversation.legal_hold.is_(True))
                            | (Conversation.workflow_stage.in_(_OPERATIONAL_HOLD_STAGES)),
                        )
                    )
                ).scalar_one()
            )

            eligible_ids = list(
                (
                    await session.execute(
                        select(Conversation.id).where(
                            *base_conds,
                            Conversation.legal_hold.is_(False),
                            Conversation.workflow_stage.notin_(_OPERATIONAL_HOLD_STAGES),
                        )
                    )
                )
                .scalars()
                .all()
            )

            purged_messages = 0
            if eligible_ids:
                del_stmt = (
                    delete(ConversationMessage)
                    .where(ConversationMessage.conversation_id.in_(eligible_ids))
                    .returning(ConversationMessage.id)
                )
                purged_ids = list((await session.execute(del_stmt)).scalars().all())
                purged_messages = len(purged_ids)

            done_at = self._now()
            session.add(
                AutomationJobRun(
                    tms_key_hash=tms_key_hash,
                    job_type="message_retention_purge",
                    status="completed",
                    processed_count=len(eligible_ids) + held_count,
                    succeeded_count=purged_messages,
                    skipped_count=held_count,
                    failed_count=0,
                    summary_metadata={
                        "retention_days": days,
                        "eligible_conversations": len(eligible_ids),
                        "held_conversations_skipped": held_count,
                        "purged_messages": purged_messages,
                    },
                    started_at=started_at,
                    completed_at=done_at,
                )
            )
            await session.commit()

        logger.info(
            "Retention purge completed days=%s purged_messages=%s held_skipped=%s",
            days,
            purged_messages,
            held_count,
        )
        return MaintenanceJobResult(
            status="completed",
            processed=len(eligible_ids) + held_count,
            succeeded=purged_messages,
            skipped=held_count,
            failed=0,
        )
