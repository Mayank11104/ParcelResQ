"""Standalone micro-transaction heartbeat runner for Conversation leases.

Maintains lease liveness during long-running work without holding PostgreSQL
row locks or open transactions across external I/O. If renewal fails (expired,
revoked by takeover/STOP, or superseded by a newer generation), `lease_lost` is
set immediately so callers abort any pre-dispatch actions cleanly.
"""

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.features.conversations.exceptions import StaleLeaseError
from app.features.conversations.repository import renew_conversation_lease
from app.features.conversations.schemas import ConversationLeaseRecord

logger = logging.getLogger(__name__)

DEFAULT_LEASE_TTL_SECONDS = 45.0
DEFAULT_LEASE_HEARTBEAT_SECONDS = 15.0


class LeaseHeartbeat:
    """Async context manager renewing a single Conversation lease on an interval."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        tms_key_hash: str,
        lease: ConversationLeaseRecord,
        ttl_seconds: float = DEFAULT_LEASE_TTL_SECONDS,
        heartbeat_seconds: float = DEFAULT_LEASE_HEARTBEAT_SECONDS,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be > 0")
        if heartbeat_seconds <= 0 or heartbeat_seconds >= ttl_seconds:
            raise ValueError("heartbeat_seconds must be > 0 and < ttl_seconds")
        self._session_factory = session_factory
        self._tms_key_hash = tms_key_hash
        self._lease = lease
        self._ttl_seconds = ttl_seconds
        self._heartbeat_seconds = heartbeat_seconds
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self._stop_event = asyncio.Event()
        self._lease_lost = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._renewals_succeeded = 0
        self._last_expires_at = lease.expires_at

    @property
    def is_lost(self) -> bool:
        """True once a renewal returned 0 rows or raised an error."""
        return self._lease_lost.is_set()

    @property
    def renewals_succeeded(self) -> int:
        return self._renewals_succeeded

    @property
    def last_expires_at(self) -> datetime:
        return self._last_expires_at

    def assert_valid(self) -> None:
        """Raise StaleLeaseError if the heartbeat detected lease loss."""
        if self._lease_lost.is_set():
            raise StaleLeaseError(
                f"Conversation lease {self._lease.lease_id} (gen={self._lease.lease_generation}) was lost"
            )

    async def renew_once(self) -> bool:
        """Execute a single standalone renewal micro-transaction."""
        now = self._now_fn()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        expires_at = now + timedelta(seconds=self._ttl_seconds)
        try:
            async with self._session_factory() as session:
                updated = await renew_conversation_lease(
                    session,
                    tms_key_hash=self._tms_key_hash,
                    conversation_id=self._lease.conversation_id,
                    lease_id=self._lease.lease_id,
                    lease_generation=self._lease.lease_generation,
                    expires_at=expires_at,
                    now=now,
                )
                await session.commit()
        except Exception:
            logger.warning(
                "Conversation lease renewal failed conv_id=%s gen=%s tenant=%s",
                self._lease.conversation_id,
                self._lease.lease_generation,
                self._tms_key_hash[:8],
            )
            self._lease_lost.set()
            return False

        if updated is None:
            self._lease_lost.set()
            return False

        self._renewals_succeeded += 1
        self._last_expires_at = expires_at
        return True

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(), timeout=self._heartbeat_seconds
                )
                return
            except asyncio.TimeoutError:
                ok = await self.renew_once()
                if not ok:
                    return

    async def __aenter__(self) -> "LeaseHeartbeat":
        self._task = asyncio.create_task(self._run_loop())
        return self

    async def __aexit__(self, *_: object) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
