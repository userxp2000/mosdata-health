"""Async rate limiter: keeps at least ``min_interval`` seconds between calls."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable


class AsyncRateLimiter:
    """Space out calls so that consecutive starts are at least ``min_interval`` apart.

    The limiter is safe to share between coroutines: a lock serialises the
    bookkeeping, while the wait itself happens inside the lock so that callers
    leave in order.
    """

    def __init__(
        self,
        min_interval: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._min_interval = min_interval
        self._clock = clock
        self._sleep = sleep
        self._lock = asyncio.Lock()
        self._next_at = 0.0

    async def acquire(self) -> None:
        """Wait until the next slot is available, then reserve it."""
        async with self._lock:
            now = self._clock()
            wait = self._next_at - now
            if wait > 0:
                await self._sleep(wait)
                now = self._clock()
            self._next_at = now + self._min_interval
