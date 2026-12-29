"""Batch mode: check many datasets with bounded concurrency and rate limiting."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence

import httpx
from pydantic import BaseModel, Field

from mosdata_health import pipeline
from mosdata_health.config import (
    BATCH_CONCURRENCY,
    DOWNLOAD_TIMEOUT_S,
    RATE_LIMIT_INTERVAL_S,
    RETRY_ATTEMPTS,
    RETRY_BACKOFF_S,
)
from mosdata_health.models import HealthCheckResult
from mosdata_health.ratelimit import AsyncRateLimiter
from mosdata_health.retry import call_with_retries


class BatchFailure(BaseModel):
    """One dataset that could not be checked."""

    dataset_id: str
    error: str


class BatchOutcome(BaseModel):
    """Results and failures of a batch run."""

    results: list[HealthCheckResult] = Field(default_factory=list)
    failures: list[BatchFailure] = Field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.results) + len(self.failures)

    @property
    def healthy_count(self) -> int:
        return sum(1 for result in self.results if result.is_healthy)

    @property
    def unhealthy_count(self) -> int:
        return sum(1 for result in self.results if not result.is_healthy)


def rate_limit_hook(limiter: AsyncRateLimiter) -> Callable[[httpx.Request], Awaitable[None]]:
    """Build an httpx request hook that paces every outgoing request."""

    async def hook(request: httpx.Request) -> None:
        await limiter.acquire()

    return hook


def make_client(min_interval: float = RATE_LIMIT_INTERVAL_S) -> httpx.AsyncClient:
    """Create the shared client for batch runs, with rate limiting enabled."""
    limiter = AsyncRateLimiter(min_interval)
    return httpx.AsyncClient(
        timeout=httpx.Timeout(DOWNLOAD_TIMEOUT_S),
        follow_redirects=True,
        event_hooks={"request": [rate_limit_hook(limiter)]},
    )


async def run_batch(
    client: httpx.AsyncClient,
    dataset_ids: Sequence[str],
    *,
    concurrency: int = BATCH_CONCURRENCY,
    attempts: int = RETRY_ATTEMPTS,
    base_delay: float = RETRY_BACKOFF_S,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> BatchOutcome:
    """Check several datasets concurrently, isolating failures per dataset.

    Args:
        client: Shared HTTP client (see ``make_client`` for rate limiting).
        dataset_ids: Dataset IDs to check, in order.
        concurrency: Maximum number of datasets checked at the same time.
        attempts: Retry attempts per dataset for transient network errors.
        base_delay: Base delay of the exponential backoff, in seconds.
        sleep: Injectable sleep, for tests.

    Returns:
        ``BatchOutcome`` with successful results and per-dataset failures.

    Raises:
        ValueError: If ``concurrency`` is less than one.
    """
    if concurrency < 1:
        raise ValueError("concurrency must be >= 1")
    semaphore = asyncio.Semaphore(concurrency)

    async def check_one(dataset_id: str) -> HealthCheckResult:
        async with semaphore:
            return await call_with_retries(
                lambda: pipeline.run_check(client, dataset_id),
                attempts=attempts,
                base_delay=base_delay,
                sleep=sleep,
            )

    outcomes = await asyncio.gather(*(check_one(ds) for ds in dataset_ids), return_exceptions=True)

    outcome = BatchOutcome()
    for dataset_id, item in zip(dataset_ids, outcomes, strict=True):
        if isinstance(item, BaseException):
            outcome.failures.append(
                BatchFailure(dataset_id=dataset_id, error=f"{type(item).__name__}: {item}")
            )
        else:
            outcome.results.append(item)
    return outcome
