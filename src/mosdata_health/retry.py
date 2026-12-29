"""Retry helper with exponential backoff for transient network failures."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

import httpx

#: HTTP statuses that usually mean "come back later".
RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})


def is_retryable(error: Exception) -> bool:
    """True for transient network failures and throttling/5xx responses."""
    if isinstance(error, httpx.TransportError):
        return True
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code in RETRYABLE_STATUSES
    return False


async def call_with_retries[T](
    operation: Callable[[], Awaitable[T]],
    *,
    attempts: int = 3,
    base_delay: float = 1.0,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> T:
    """Run ``operation``, retrying transient failures with exponential backoff.

    The delay before retry ``n`` is ``base_delay * 2 ** n`` seconds.

    Raises:
        ValueError: If ``attempts`` is less than one.
        Exception: The last error, once every attempt has failed, or the first
            error when it is not retryable.
    """
    if attempts < 1:
        raise ValueError("attempts must be >= 1")
    for attempt in range(attempts):
        try:
            return await operation()
        except Exception as error:
            if not is_retryable(error) or attempt == attempts - 1:
                raise
            await sleep(base_delay * (2**attempt))
    raise AssertionError("unreachable")  # pragma: no cover
