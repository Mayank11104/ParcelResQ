"""Durable periodic NDR polling service with lease protection and request budgets."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.features.automation.models import AutomationJobRun, NdrIngestionState
from app.features.ndr.repository import upsert_ndr_batch
from app.integrations.dellivery_tms import DelliveryTMSClient, DelliveryTMSError
from app.shared.dependencies import TenantContext
from app.shared.enums import RequestPriority
from app.shared.security import redact_sensitive_text

logger = logging.getLogger(__name__)

DEFAULT_POLL_SOURCE_KEY = "open_poll"
DEFAULT_POLL_LEASE_SECONDS = 90.0

TenantProvider = Callable[[], Awaitable[list[TenantContext]]]


@dataclass(frozen=True)
class PollCycleResult:
    """Sanitized outcome metrics from a single tenant poll cycle."""

    status: str  # completed | partial | skipped_busy | failed
    pages_fetched: int = 0
    fetched_count: int = 0
    created_count: int = 0
    updated_count: int = 0
    next_page_checkpoint: int = 1
    error_code: str | None = None


class ContinuousNdrPoller:
    """Single-process periodic NDR ingestion coordinator (--workers 1 model).

    - Uses a PostgreSQL row lease in `ndr_ingestion_state` to prevent overlapping
      poll cycles and recover seamlessly after crashes.
    - Uses `RequestPriority.BACKGROUND` on the shared TMS rate limiter so LIVE
      customer/operator actions always preempt polling.
    - Never holds DB locks across external HTTP calls and never sends messages.
    """

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        tms_client: DelliveryTMSClient,
        source_key: str = DEFAULT_POLL_SOURCE_KEY,
        status_filter: str = "open",
        per_page: int = 50,
        max_pages_per_cycle: int = 5,
        lease_seconds: float = DEFAULT_POLL_LEASE_SECONDS,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        if per_page < 1 or per_page > 50:
            raise ValueError("per_page must be between 1 and 50")
        if max_pages_per_cycle < 1:
            raise ValueError("max_pages_per_cycle must be >= 1")
        self._session_factory = session_factory
        self._tms_client = tms_client
        self._source_key = source_key
        self._status_filter = status_filter
        self._per_page = per_page
        self._max_pages_per_cycle = max_pages_per_cycle
        self._lease_seconds = lease_seconds
        self._now_fn = now_fn

    def _now(self) -> datetime:
        if self._now_fn is not None:
            dt = self._now_fn()
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc)

    async def get_status(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
    ) -> NdrIngestionState | None:
        stmt = select(NdrIngestionState).where(
            NdrIngestionState.tms_key_hash == tms_key_hash,
            NdrIngestionState.source_key == self._source_key,
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def _acquire_lease(
        self,
        *,
        tms_key_hash: str,
        owner: UUID,
    ) -> tuple[int, int] | None:
        now = self._now()
        exp = now + timedelta(seconds=self._lease_seconds)
        async with self._session_factory() as session:
            ins = (
                pg_insert(NdrIngestionState)
                .values(
                    tms_key_hash=tms_key_hash,
                    source_key=self._source_key,
                    last_page_checkpoint=1,
                    last_status="idle",
                )
                .on_conflict_do_nothing(
                    constraint="uq_ndr_ingestion_state_tenant_source"
                )
            )
            await session.execute(ins)
            row = (
                await session.execute(
                    select(NdrIngestionState)
                    .where(
                        NdrIngestionState.tms_key_hash == tms_key_hash,
                        NdrIngestionState.source_key == self._source_key,
                    )
                    .with_for_update()
                )
            ).scalar_one()
            if row.lease_owner is not None and row.lease_expires_at is not None:
                lease_exp = row.lease_expires_at
                if lease_exp.tzinfo is None:
                    lease_exp = lease_exp.replace(tzinfo=timezone.utc)
                if lease_exp > now:
                    await session.rollback()
                    return None
            row.lease_owner = owner
            row.lease_generation = row.lease_generation + 1
            row.lease_expires_at = exp
            row.last_status = "running"
            row.last_poll_started_at = now
            row.updated_at = now
            start_page = max(1, row.last_page_checkpoint)
            gen = row.lease_generation
            await session.commit()
            return start_page, gen

    async def poll_once(
        self,
        *,
        tenant: TenantContext,
        max_pages: int | None = None,
    ) -> PollCycleResult:
        """Run one bounded, non-overlapping poll cycle for a single tenant."""
        budget = max_pages if max_pages is not None else self._max_pages_per_cycle
        if budget < 1:
            raise ValueError("max_pages must be >= 1")
        owner = uuid4()
        acquired = await self._acquire_lease(
            tms_key_hash=tenant.tms_key_hash, owner=owner
        )
        if acquired is None:
            return PollCycleResult(status="skipped_busy")

        page, lease_gen = acquired
        pages_fetched = 0
        fetched_total = 0
        created_total = 0
        updated_total = 0
        cycle_status = "partial"
        err_code: str | None = None
        err_msg: str | None = None

        run_started = self._now()
        try:
            while pages_fetched < budget:
                # External HTTP GET strictly outside any DB transaction/lock
                page_resp = await self._tms_client.get_ndr_page(
                    status=self._status_filter,
                    page=page,
                    per_page=self._per_page,
                    api_key=tenant.raw_api_key,
                    priority=RequestPriority.BACKGROUND,
                )
                pages_fetched += 1
                fetched_total += len(page_resp.data)

                next_page = (
                    1
                    if page_resp.next_page is None or page_resp.next_page <= page
                    else page_resp.next_page
                )
                wrapped_end = page_resp.next_page is None or page_resp.next_page <= page

                ck_now = self._now()
                async with self._session_factory() as session:
                    created, updated = await upsert_ndr_batch(
                        session,
                        tms_key_hash=tenant.tms_key_hash,
                        items=page_resp.data,
                        source="polling",
                    )
                    created_total += created
                    updated_total += updated

                    row = (
                        await session.execute(
                            select(NdrIngestionState)
                            .where(
                                NdrIngestionState.tms_key_hash == tenant.tms_key_hash,
                                NdrIngestionState.source_key == self._source_key,
                                NdrIngestionState.lease_owner == owner,
                                NdrIngestionState.lease_generation == lease_gen,
                            )
                            .with_for_update()
                        )
                    ).scalar_one_or_none()
                    if row is not None:
                        row.last_page_checkpoint = next_page
                        row.lease_expires_at = ck_now + timedelta(
                            seconds=self._lease_seconds
                        )
                        row.updated_at = ck_now
                    await session.commit()

                page = next_page
                if wrapped_end:
                    cycle_status = "completed"
                    break
        except DelliveryTMSError as exc:
            cycle_status = "failed"
            err_code = (
                exc.error_code
                or (f"HTTP_{exc.status_code}" if exc.status_code else "TMS_ERROR")
            )[:64]
            err_msg = redact_sensitive_text(exc.message)[:500]
            logger.warning(
                "NDR poll failed tenant=%s page=%s code=%s",
                tenant.masked_key,
                page,
                err_code,
            )
        except Exception as exc:
            cycle_status = "failed"
            err_code = "POLL_RUNTIME_ERROR"
            err_msg = type(exc).__name__
            logger.exception("Unexpected NDR poll error tenant=%s", tenant.masked_key)

        done_now = self._now()
        async with self._session_factory() as session:
            row = (
                await session.execute(
                    select(NdrIngestionState)
                    .where(
                        NdrIngestionState.tms_key_hash == tenant.tms_key_hash,
                        NdrIngestionState.source_key == self._source_key,
                        NdrIngestionState.lease_owner == owner,
                        NdrIngestionState.lease_generation == lease_gen,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if row is not None:
                row.last_status = cycle_status
                row.last_fetched_count = fetched_total
                row.last_created_count = created_total
                row.last_updated_count = updated_total
                row.last_request_count = pages_fetched
                row.last_poll_completed_at = done_now
                if cycle_status in ("completed", "partial"):
                    row.last_success_at = done_now
                    row.last_error_code = None
                    row.last_error_message = None
                else:
                    row.last_error_code = err_code
                    row.last_error_message = err_msg
                row.lease_owner = None
                row.lease_expires_at = None
                row.updated_at = done_now

            session.add(
                AutomationJobRun(
                    tms_key_hash=tenant.tms_key_hash,
                    job_type="ndr_poll",
                    status=cycle_status,
                    processed_count=fetched_total,
                    succeeded_count=created_total + updated_total,
                    skipped_count=0,
                    failed_count=1 if cycle_status == "failed" else 0,
                    summary_metadata={
                        "pages_fetched": pages_fetched,
                        "created_count": created_total,
                        "updated_count": updated_total,
                        "next_page_checkpoint": page,
                    },
                    error_code=err_code,
                    error_message=err_msg,
                    started_at=run_started,
                    completed_at=done_now,
                )
            )
            await session.commit()

        return PollCycleResult(
            status=cycle_status,
            pages_fetched=pages_fetched,
            fetched_count=fetched_total,
            created_count=created_total,
            updated_count=updated_total,
            next_page_checkpoint=page,
            error_code=err_code,
        )

    async def run_forever(
        self,
        *,
        tenant_provider: TenantProvider,
        interval_seconds: float,
        stop_event: asyncio.Event,
    ) -> None:
        """Periodically poll configured tenants until stop_event is set."""
        while not stop_event.is_set():
            try:
                tenants = await tenant_provider()
                for tenant in tenants:
                    if stop_event.is_set():
                        break
                    await self.poll_once(tenant=tenant)
            except Exception:
                logger.exception("Continuous NDR poller loop failed")
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
            except asyncio.TimeoutError:
                continue
