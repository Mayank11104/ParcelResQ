"""Reusable single-process sliding-window rate limiter for perimeter abuse control.

Note: In-memory state is valid only for ParcelResQ's single-worker (`--workers 1`)
deployment model. Multi-instance scaling requires a shared store (e.g. Redis).
"""

from collections import deque
import hashlib
import math
import threading
import time
from collections.abc import Callable


def hash_rate_limit_subject(raw_value: str) -> str:
    """Hash IP addresses or usernames before keying/logging to avoid raw PII."""
    return hashlib.sha256(raw_value.strip().lower().encode("utf-8")).hexdigest()[:24]


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window counter returning retry-after hints."""

    def __init__(
        self,
        *,
        max_requests: int,
        window_seconds: float,
        time_fn: Callable[[], float] | None = None,
        max_keys: int = 10_000,
    ) -> None:
        if max_requests < 1:
            raise ValueError("max_requests must be >= 1")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be > 0")
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._time_fn = time_fn or time.monotonic
        self._max_keys = max_keys
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def check_and_record(self, key: str) -> tuple[bool, int]:
        """Atomically test limit and record hit. Returns `(allowed, retry_after_seconds)`."""
        now = self._time_fn()
        cutoff = now - self._window_seconds

        with self._lock:
            # Opportunistic pruning prevents unbounded memory growth under churn
            if len(self._buckets) >= self._max_keys and key not in self._buckets:
                stale_keys = [
                    k for k, dq in self._buckets.items() if not dq or dq[-1] <= cutoff
                ]
                for sk in stale_keys:
                    self._buckets.pop(sk, None)
                if len(self._buckets) >= self._max_keys:
                    oldest_key = next(iter(self._buckets))
                    self._buckets.pop(oldest_key, None)

            dq = self._buckets.get(key)
            if dq is None:
                dq = deque()
                self._buckets[key] = dq

            while dq and dq[0] <= cutoff:
                dq.popleft()

            if len(dq) >= self._max_requests:
                retry_after = max(1, math.ceil((dq[0] + self._window_seconds) - now))
                return False, retry_after

            dq.append(now)
            return True, 0

    def reset(self) -> None:
        """Clear all rate-limit buckets (intended for isolated tests)."""
        with self._lock:
            self._buckets.clear()
