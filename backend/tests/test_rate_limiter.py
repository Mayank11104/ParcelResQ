"""Unit tests for single-process per-key sliding-window rate limiter."""

import asyncio

from app.integrations.dellivery_tms.rate_limiter import PerKeyRateLimiterRegistry
from app.shared.enums import RequestPriority


async def test_concurrent_requests_sharing_key_respect_25_rpm_cap() -> None:
    now = 0.0

    def clock() -> float:
        return now

    async def fake_sleep(seconds: float) -> None:
        nonlocal now
        now += seconds
        await asyncio.sleep(0)

    limiter = PerKeyRateLimiterRegistry(
        rpm_limit=25,
        window_seconds=60.0,
        clock=clock,
        sleep_fn=fake_sleep,
    )

    acquired_times: list[float] = []

    async def worker() -> None:
        await limiter.acquire("tms_shared_key_1", priority=RequestPriority.LIVE)
        acquired_times.append(clock())

    await asyncio.gather(*(worker() for _ in range(30)))

    assert len(acquired_times) == 30
    first_window = [t for t in acquired_times if t < 60.0]
    second_window = [t for t in acquired_times if t >= 60.0]
    assert len(first_window) == 25
    assert len(second_window) == 5


async def test_live_requests_preempt_background_requests_on_same_key() -> None:
    now = 0.0
    sleeping_count = 0
    both_waiting = asyncio.Event()
    release_clock = asyncio.Event()

    def clock() -> float:
        return now

    async def fake_sleep(seconds: float) -> None:
        nonlocal now, sleeping_count
        target = now + seconds
        sleeping_count += 1
        if sleeping_count >= 2:
            both_waiting.set()
        await release_clock.wait()
        now = max(now, target)
        await asyncio.sleep(0)

    limiter = PerKeyRateLimiterRegistry(
        rpm_limit=1,
        window_seconds=60.0,
        clock=clock,
        sleep_fn=fake_sleep,
    )

    order: list[str] = []

    # Consume the initial slot at t=0.0
    await limiter.acquire("tms_shared_key_2", priority=RequestPriority.LIVE)

    async def bg_task() -> None:
        await limiter.acquire("tms_shared_key_2", priority=RequestPriority.BACKGROUND)
        order.append("background")

    async def live_task() -> None:
        await limiter.acquire("tms_shared_key_2", priority=RequestPriority.LIVE)
        order.append("live")

    # Background task queues first while bucket is full at t=0.0, then live task queues
    t_bg = asyncio.create_task(bg_task())
    await asyncio.sleep(0)
    t_live = asyncio.create_task(live_task())
    await both_waiting.wait()

    release_clock.set()
    await asyncio.gather(t_bg, t_live)

    assert order == ["live", "background"]


async def test_429_retry_after_blocks_same_key_only() -> None:
    now = 0.0

    def clock() -> float:
        return now

    async def fake_sleep(seconds: float) -> None:
        nonlocal now
        now += seconds
        await asyncio.sleep(0)

    limiter = PerKeyRateLimiterRegistry(
        rpm_limit=25,
        window_seconds=60.0,
        clock=clock,
        sleep_fn=fake_sleep,
    )

    await limiter.notify_rate_limited("tms_key_alpha", 7.5)

    # Different key is completely unaffected
    await limiter.acquire("tms_key_beta", priority=RequestPriority.LIVE)
    assert clock() == 0.0

    # Same key waits for Retry-After
    await limiter.acquire("tms_key_alpha", priority=RequestPriority.LIVE)
    assert clock() >= 7.5
