"""Durable, resumable historical NDR backfill manager (zero auto-messaging).

Guarantees:
- Imports existing open NDRs via `GET /v1/ndr?status=<status>&page=P&per_page=N`
  using `RequestPriority.BACKGROUND` on the shared per-key TMS rate limiter.
- Never sends customer messages, never creates conversations, and never triggers
  recovery mutations during backfill.
- Checkpoints every page in PostgreSQL (`ndr_backfill_jobs`) so pause, failure,
  and process crashes resume cleanly without losing progress.
- Detects source pagination drift (`total` changes or cross-page duplicate overlap)
  and performs at most one bounded safety rescan pass with idempotent upserts.
"""

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
import hashlib
import logging
from uuid import UUID, uuid4

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.features.automation.models import NdrBackfillJob
from app.features.ndr.repository import upsert_ndr_batch
from app.integrations.dellivery_tms import DelliveryTMSClient, DelliveryTMSError
from app.shared.dependencies import TenantContext
from app.shared.enums import RequestPriority
from app.shared.security import redact_sensitive_text

logger = logging.getLogger(__name__)

DEFAULT_BACKFILL_LEASE_SECONDS = 120.0
MAX_SAFETY_RESCANS = 1


class BackfillConflictError(Exception):
    """Raised when an active backfill job already exists for this tenant/filter."""


class BackfillNotFoundError(Exception):
    """Raised when a backfill job does not exist for this tenant."""


class BackfillStateError(Exception):
    """Raised when a requested pause/resume transition is invalid for the job state."""


def _short_id(ndr_id: str) -> str:
    return hashlib.sha256(ndr_id.encode("utf-8")).hexdigest()[:12]


class HistoricalNdrBackfillManager:
    """PostgreSQL-backed historical NDR backfill engine (--workers 1 model)."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        tms_client: DelliveryTMSClient,
        lease_seconds: float = DEFAULT_BACKFILL_LEASE_SECONDS,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._tms_client = tms_client
        self._lease_seconds = lease_seconds
        self._now_fn = now_fn

    def _now(self) -> datetime:
        if self._now_fn is not None:
            dt = self._now_fn()
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc)

    async def start_job(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        status_filter: str = "open",
        per_page: int = 50,
    ) -> NdrBackfillJob:
        """Create a new durable pending backfill job (single active per tenant+filter)."""
        if per_page < 1 or per_page > 50:
            raise ValueError("per_page must be between 1 and 50")
        clean_status = status_filter.strip() or "open"
        job = NdrBackfillJob(
            tms_key_hash=tms_key_hash,
            status_filter=clean_status,
            per_page=per_page,
            status="pending",
            current_page=1,
            last_completed_page=0,
            checkpoint_metadata={"rescans_performed": 0, "source_shift_detected": False},
        )
        session.add(job)
        try:
            await session.commit()
            await session.refresh(job)
            return job
        except IntegrityError as exc:
            await session.rollback()
            raise BackfillConflictError(
                f"An active backfill job already exists for status='{clean_status}'"
            ) from exc

    async def get_job(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        job_id: UUID,
    ) -> NdrBackfillJob | None:
        stmt = select(NdrBackfillJob).where(
            NdrBackfillJob.id == job_id,
            NdrBackfillJob.tms_key_hash == tms_key_hash,
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def list_jobs(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        limit: int = 20,
    ) -> list[NdrBackfillJob]:
        stmt = (
            select(NdrBackfillJob)
            .where(NdrBackfillJob.tms_key_hash == tms_key_hash)
            .order_by(NdrBackfillJob.created_at.desc(), NdrBackfillJob.id.asc())
            .limit(max(1, min(limit, 100)))
        )
        return list((await session.execute(stmt)).scalars().all())

    async def pause_job(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        job_id: UUID,
    ) -> NdrBackfillJob:
        """Pause a pending or running backfill job cleanly while preserving checkpoints."""
        now = self._now()
        stmt = (
            select(NdrBackfillJob)
            .where(
                NdrBackfillJob.id == job_id,
                NdrBackfillJob.tms_key_hash == tms_key_hash,
            )
            .with_for_update()
        )
        job = (await session.execute(stmt)).scalar_one_or_none()
        if job is None:
            raise BackfillNotFoundError("Backfill job not found for tenant")
        if job.status in ("completed",):
            raise BackfillStateError("Completed backfill job cannot be paused")
        job.status = "paused"
        job.paused_at = now
        job.lease_owner = None
        job.lease_expires_at = None
        job.updated_at = now
        await session.commit()
        await session.refresh(job)
        return job

    async def resume_job(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        job_id: UUID,
    ) -> NdrBackfillJob:
        """Resume a paused or failed backfill job from its last safe checkpoint."""
        now = self._now()
        stmt = (
            select(NdrBackfillJob)
            .where(
                NdrBackfillJob.id == job_id,
                NdrBackfillJob.tms_key_hash == tms_key_hash,
            )
            .with_for_update()
        )
        job = (await session.execute(stmt)).scalar_one_or_none()
        if job is None:
            raise BackfillNotFoundError("Backfill job not found for tenant")
        if job.status not in ("paused", "failed"):
            raise BackfillStateError(
                f"Only paused or failed backfill jobs can be resumed (current={job.status})"
            )
        job.status = "pending"
        job.paused_at = None
        job.current_page = max(1, job.last_completed_page + 1)
        job.lease_owner = None
        job.lease_expires_at = None
        job.last_error_code = None
        job.last_error_message = None
        job.updated_at = now
        try:
            await session.commit()
            await session.refresh(job)
            return job
        except IntegrityError as exc:
            await session.rollback()
            raise BackfillConflictError(
                "Another active backfill job already exists for this tenant and filter"
            ) from exc

    async def _acquire_job_lease(
        self,
        *,
        tms_key_hash: str,
        job_id: UUID,
        owner: UUID,
    ) -> NdrBackfillJob | None:
        now = self._now()
        exp = now + timedelta(seconds=self._lease_seconds)
        async with self._session_factory() as session:
            row = (
                await session.execute(
                    select(NdrBackfillJob)
                    .where(
                        NdrBackfillJob.id == job_id,
                        NdrBackfillJob.tms_key_hash == tms_key_hash,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            if row.status not in ("pending", "running"):
                return None
            if row.lease_owner is not None and row.lease_expires_at is not None:
                lease_exp = row.lease_expires_at
                if lease_exp.tzinfo is None:
                    lease_exp = lease_exp.replace(tzinfo=timezone.utc)
                if lease_exp > now:
                    return None
            row.status = "running"
            if row.started_at is None:
                row.started_at = now
            row.lease_owner = owner
            row.lease_generation = row.lease_generation + 1
            row.lease_expires_at = exp
            row.current_page = max(1, row.last_completed_page + 1)
            row.updated_at = now
            await session.commit()
            await session.refresh(row)
            return row

    async def run_job(
        self,
        *,
        tenant: TenantContext,
        job_id: UUID,
        max_pages: int = 50,
    ) -> NdrBackfillJob:
        """Execute up to `max_pages` pages for a backfill job with crash-safe checkpoints.

        Never holds DB locks across external TMS HTTP requests and never sends
        any customer messages or creates conversations/recovery operations.
        """
        if max_pages < 1:
            raise ValueError("max_pages must be >= 1")
        owner = uuid4()
        leased = await self._acquire_job_lease(
            tms_key_hash=tenant.tms_key_hash,
            job_id=job_id,
            owner=owner,
        )
        if leased is None:
            async with self._session_factory() as session:
                existing = await self.get_job(
                    session, tms_key_hash=tenant.tms_key_hash, job_id=job_id
                )
                if existing is None:
                    raise BackfillNotFoundError("Backfill job not found for tenant")
                return existing

        lease_gen = leased.lease_generation
        meta = dict(leased.checkpoint_metadata or {})
        seen_hashes: set[str] = set(meta.get("seen_hashes_tail", []))
        pages_processed = 0

        try:
            while pages_processed < max_pages:
                # Short read TX: verify job wasn't paused or stolen
                async with self._session_factory() as session:
                    current = await self.get_job(
                        session, tms_key_hash=tenant.tms_key_hash, job_id=job_id
                    )
                    if current is None:
                        raise BackfillNotFoundError("Backfill job disappeared")
                    if (
                        current.status != "running"
                        or current.lease_owner != owner
                        or current.lease_generation != lease_gen
                    ):
                        return current
                    page_to_fetch = current.current_page
                    per_page = current.per_page
                    status_filter = current.status_filter

                # External TMS GET strictly outside any DB transaction/lock
                try:
                    page_resp = await self._tms_client.get_ndr_page(
                        status=status_filter,
                        page=page_to_fetch,
                        per_page=per_page,
                        api_key=tenant.raw_api_key,
                        priority=RequestPriority.BACKGROUND,
                    )
                except DelliveryTMSError as exc:
                    err_now = self._now()
                    async with self._session_factory() as session:
                        row = (
                            await session.execute(
                                select(NdrBackfillJob)
                                .where(
                                    NdrBackfillJob.id == job_id,
                                    NdrBackfillJob.tms_key_hash == tenant.tms_key_hash,
                                    NdrBackfillJob.lease_owner == owner,
                                    NdrBackfillJob.lease_generation == lease_gen,
                                )
                                .with_for_update()
                            )
                        ).scalar_one_or_none()
                        if row is not None:
                            row.status = "failed"
                            row.records_failed = row.records_failed + 1
                            row.last_error_code = (
                                exc.error_code
                                or (f"HTTP_{exc.status_code}" if exc.status_code else "TMS_ERROR")
                            )[:64]
                            row.last_error_message = redact_sensitive_text(exc.message)[:500]
                            row.lease_owner = None
                            row.lease_expires_at = None
                            row.updated_at = err_now
                            await session.commit()
                            await session.refresh(row)
                            return row
                    raise

                # Detect pagination shift (total changed OR cross-page overlap)
                prev_total = meta.get("last_total")
                if prev_total is not None and prev_total != page_resp.total:
                    meta["source_shift_detected"] = True
                meta["last_total"] = page_resp.total

                page_overlap = 0
                for item in page_resp.data:
                    h = _short_id(item.ndr_id)
                    if h in seen_hashes:
                        page_overlap += 1
                    else:
                        seen_hashes.add(h)
                if page_to_fetch > 1 and page_overlap > 0:
                    meta["source_shift_detected"] = True

                # Keep stored hash tail bounded so JSONB stays small even on huge backfills
                if len(seen_hashes) > 4000:
                    meta["seen_hashes_tail"] = sorted(seen_hashes)[-2000:]
                else:
                    meta["seen_hashes_tail"] = sorted(seen_hashes)

                # Short write TX: idempotent batch import + durable page checkpoint
                ck_now = self._now()
                async with self._session_factory() as session:
                    row = (
                        await session.execute(
                            select(NdrBackfillJob)
                            .where(
                                NdrBackfillJob.id == job_id,
                                NdrBackfillJob.tms_key_hash == tenant.tms_key_hash,
                                NdrBackfillJob.lease_owner == owner,
                                NdrBackfillJob.lease_generation == lease_gen,
                            )
                            .with_for_update()
                        )
                    ).scalar_one_or_none()
                    if row is None or row.status != "running":
                        await session.rollback()
                        async with self._session_factory() as s2:
                            latest = await self.get_job(
                                s2, tms_key_hash=tenant.tms_key_hash, job_id=job_id
                            )
                            assert latest is not None
                            return latest

                    created, updated = await upsert_ndr_batch(
                        session,
                        tms_key_hash=tenant.tms_key_hash,
                        items=page_resp.data,
                        source="polling",
                    )
                    row.records_discovered = row.records_discovered + len(page_resp.data)
                    row.records_imported = row.records_imported + created
                    row.records_skipped = row.records_skipped + updated
                    meta["updated_count"] = int(meta.get("updated_count", 0)) + updated
                    row.last_completed_page = page_to_fetch
                    pages_processed += 1

                    if page_resp.next_page is None or page_resp.next_page <= page_to_fetch:
                        rescans_done = int(meta.get("rescans_performed", 0))
                        if (
                            meta.get("source_shift_detected") is True
                            and rescans_done < MAX_SAFETY_RESCANS
                        ):
                            meta["rescans_performed"] = rescans_done + 1
                            meta["source_shift_detected"] = False
                            row.last_completed_page = 0
                            row.current_page = 1
                            row.lease_expires_at = ck_now + timedelta(
                                seconds=self._lease_seconds
                            )
                            logger.info(
                                "Backfill job_id=%s detected source shift; scheduling bounded safety rescan #1",
                                job_id,
                            )
                        else:
                            row.status = "completed"
                            row.completed_at = ck_now
                            row.lease_owner = None
                            row.lease_expires_at = None
                    else:
                        row.current_page = page_resp.next_page
                        row.lease_expires_at = ck_now + timedelta(
                            seconds=self._lease_seconds
                        )

                    row.checkpoint_metadata = dict(meta)
                    row.updated_at = ck_now
                    await session.commit()
                    await session.refresh(row)

                    if row.status == "completed":
                        return row

            # Budget exhausted: release lease cleanly with status='pending' for next slice
            rel_now = self._now()
            async with self._session_factory() as session:
                row = (
                    await session.execute(
                        select(NdrBackfillJob)
                        .where(
                            NdrBackfillJob.id == job_id,
                            NdrBackfillJob.tms_key_hash == tenant.tms_key_hash,
                            NdrBackfillJob.lease_owner == owner,
                            NdrBackfillJob.lease_generation == lease_gen,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if row is not None and row.status == "running":
                    row.status = "pending"
                    row.lease_owner = None
                    row.lease_expires_at = None
                    row.updated_at = rel_now
                    await session.commit()
                    await session.refresh(row)
                    return row
                async with self._session_factory() as s2:
                    latest = await self.get_job(
                        s2, tms_key_hash=tenant.tms_key_hash, job_id=job_id
                    )
                    assert latest is not None
                    return latest
        except Exception:
            rel_now = self._now()
            async with self._session_factory() as session:
                row = (
                    await session.execute(
                        select(NdrBackfillJob)
                        .where(
                            NdrBackfillJob.id == job_id,
                            NdrBackfillJob.tms_key_hash == tenant.tms_key_hash,
                            NdrBackfillJob.lease_owner == owner,
                            NdrBackfillJob.lease_generation == lease_gen,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if row is not None and row.status == "running":
                    row.status = "failed"
                    row.records_failed = row.records_failed + 1
                    row.last_error_code = "BACKFILL_RUNTIME_ERROR"
                    row.last_error_message = "Unexpected error during backfill execution"
                    row.lease_owner = None
                    row.lease_expires_at = None
                    row.updated_at = rel_now
                    await session.commit()
            raise
