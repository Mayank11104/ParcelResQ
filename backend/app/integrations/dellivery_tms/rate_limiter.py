"""Single-process, per-key asynchronous rate limiter with priority scheduling.

Note: Designed for a single backend process without Redis. If ParcelResQ is later
scaled across multiple backend worker processes, replace this registry with a
shared external limiter so combined throughput does not exceed 30 RPM per key.
"""

import asyncio
import heapq
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from app.shared.enums import RequestPriority
from app.shared.security import hash_api_key


@dataclass
class _KeyBucket:
    """Per-API-key sliding window and priority wait queue."""

    condition: asyncio.Condition = field(default_factory=asyncio.Condition)
    timestamps: deque[float] = field(default_factory=deque)
    blocked_until: float = 0.0
    wait_heap: list[tuple[int, int]] = field(default_factory=list)
    next_seq: int = 0


class PerKeyRateLimiterRegistry:
    """Coordinates all concurrent requests sharing a Dellivery TMS API key."""

    def __init__(
        self,
        *,
        rpm_limit: int = 25,
        window_seconds: float = 60.0,
        clock: Callable[[], float] | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        if rpm_limit < 1:
            raise ValueError("rpm_limit must be >= 1")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be > 0")

        self._rpm_limit = rpm_limit
        self._window_seconds = window_seconds
        self._clock = clock or time.monotonic
        self._sleep_fn = sleep_fn
        self._buckets: dict[str, _KeyBucket] = {}
        self._registry_lock = asyncio.Lock()

    async def _get_bucket(self, api_key: str) -> _KeyBucket:
        key_hash = hash_api_key(api_key)
        async with self._registry_lock:
            bucket = self._buckets.get(key_hash)
            if bucket is None:
                bucket = _KeyBucket()
                self._buckets[key_hash] = bucket
            return bucket

    def _prune_expired(self, bucket: _KeyBucket, now: float) -> None:
        cutoff = now - self._window_seconds
        while bucket.timestamps and bucket.timestamps[0] <= cutoff:
            bucket.timestamps.popleft()

    def _compute_wait_time(self, bucket: _KeyBucket, now: float) -> float:
        retry_wait = max(0.0, bucket.blocked_until - now)
        window_wait = 0.0
        if len(bucket.timestamps) >= self._rpm_limit:
            window_wait = max(0.0, (bucket.timestamps[0] + self._window_seconds) - now)
        return max(retry_wait, window_wait)

    async def acquire(
        self,
        api_key: str,
        priority: RequestPriority = RequestPriority.LIVE,
    ) -> None:
        """Wait until a request slot is available for the given key and priority.

        Higher-priority requests (RequestPriority.LIVE) always preempt queued
        background requests (RequestPriority.BACKGROUND) sharing the same key.
        """
        bucket = await self._get_bucket(api_key)
        async with bucket.condition:
            seq = bucket.next_seq
            bucket.next_seq += 1
            entry = (int(priority), seq)
            heapq.heappush(bucket.wait_heap, entry)
            bucket.condition.notify_all()
            try:
                while True:
                    now = self._clock()
                    self._prune_expired(bucket, now)

                    if bucket.wait_heap[0] != entry:
                        await bucket.condition.wait()
                        continue

                    wait_time = self._compute_wait_time(bucket, now)
                    if wait_time <= 0.0:
                        heapq.heappop(bucket.wait_heap)
                        bucket.timestamps.append(now)
                        bucket.condition.notify_all()
                        return

                    if self._sleep_fn is None:
                        try:
                            await asyncio.wait_for(
                                bucket.condition.wait(),
                                timeout=wait_time,
                            )
                        except TimeoutError:
                            pass
                    else:
                        bucket.condition.release()
                        try:
                            await self._sleep_fn(wait_time)
                        finally:
                            await bucket.condition.acquire()
            finally:
                if entry in bucket.wait_heap:
                    bucket.wait_heap.remove(entry)
                    heapq.heapify(bucket.wait_heap)
                    bucket.condition.notify_all()

    async def notify_rate_limited(self, api_key: str, retry_after_seconds: float) -> None:
        """Apply an HTTP 429 Retry-After pause across all callers using this key."""
        bucket = await self._get_bucket(api_key)
        pause = max(0.0, retry_after_seconds)
        async with bucket.condition:
            target = self._clock() + pause
            if target > bucket.blocked_until:
                bucket.blocked_until = target
            bucket.condition.notify_all()
