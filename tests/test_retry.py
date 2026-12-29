"""Tests for the retry helper and the rate limiter."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from mosdata_health.ratelimit import AsyncRateLimiter
from mosdata_health.retry import RETRYABLE_STATUSES, call_with_retries, is_retryable


def http_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://example.test/x")
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError("boom", request=request, response=response)


class TestIsRetryable:
    def test_transport_errors_are_retryable(self) -> None:
        assert is_retryable(httpx.ConnectError("no route")) is True
        assert is_retryable(httpx.ReadTimeout("slow")) is True

    def test_5xx_and_429_are_retryable(self) -> None:
        for status in RETRYABLE_STATUSES:
            assert is_retryable(http_error(status)) is True

    def test_4xx_is_not_retryable(self) -> None:
        assert is_retryable(http_error(404)) is False

    def test_other_errors_are_not_retryable(self) -> None:
        assert is_retryable(ValueError("nope")) is False


class TestCallWithRetries:
    async def test_succeeds_first_time(self) -> None:
        calls = 0

        async def op() -> str:
            nonlocal calls
            calls += 1
            return "ok"

        delays: list[float] = []

        async def sleep(delay: float) -> None:
            delays.append(delay)

        assert await call_with_retries(op, sleep=sleep) == "ok"
        assert calls == 1
        assert delays == []

    async def test_retries_transient_error_with_backoff(self) -> None:
        calls = 0

        async def op() -> str:
            nonlocal calls
            calls += 1
            if calls < 3:
                raise httpx.ConnectError("no route")
            return "ok"

        delays: list[float] = []

        async def sleep(delay: float) -> None:
            delays.append(delay)

        assert await call_with_retries(op, attempts=3, base_delay=2.0, sleep=sleep) == "ok"
        assert delays == [2.0, 4.0]

    async def test_raises_after_last_attempt(self) -> None:
        async def op() -> str:
            raise httpx.ConnectError("no route")

        async def sleep(delay: float) -> None:
            pass

        with pytest.raises(httpx.ConnectError):
            await call_with_retries(op, attempts=2, sleep=sleep)

    async def test_non_retryable_error_is_raised_immediately(self) -> None:
        calls = 0

        async def op() -> str:
            nonlocal calls
            calls += 1
            raise ValueError("bad data")

        async def sleep(delay: float) -> None:
            pass

        with pytest.raises(ValueError, match="bad data"):
            await call_with_retries(op, attempts=3, sleep=sleep)
        assert calls == 1

    async def test_attempts_must_be_positive(self) -> None:
        async def op() -> str:
            return "ok"

        with pytest.raises(ValueError, match="attempts"):
            await call_with_retries(op, attempts=0)


class TestRateLimiter:
    async def test_spaces_out_calls(self) -> None:
        now = 0.0
        sleeps: list[float] = []

        def clock() -> float:
            return now

        async def sleep(delay: float) -> None:
            nonlocal now
            sleeps.append(delay)
            now += delay

        limiter = AsyncRateLimiter(0.5, clock=clock, sleep=sleep)
        await limiter.acquire()
        await limiter.acquire()
        await limiter.acquire()

        assert sleeps == [0.5, 0.5]

    async def test_no_wait_when_interval_has_passed(self) -> None:
        now = 0.0
        sleeps: list[float] = []

        def clock() -> float:
            return now

        async def sleep(delay: float) -> None:
            sleeps.append(delay)

        limiter = AsyncRateLimiter(0.5, clock=clock, sleep=sleep)
        await limiter.acquire()
        now = 10.0
        await limiter.acquire()

        assert sleeps == []

    async def test_default_sleep_is_used(self) -> None:
        limiter = AsyncRateLimiter(0.0)
        await limiter.acquire()
        await asyncio.sleep(0)
