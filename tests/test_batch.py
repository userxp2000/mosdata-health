"""Tests for batch mode: bounded concurrency, failure isolation, rate limiting."""

from __future__ import annotations

import asyncio

import httpx
import pytest
from conftest import DATASET_ID, ROWS_JSON, make_raw, rows_payload

from mosdata_health import batch as batch_module
from mosdata_health import pipeline
from mosdata_health.batch import BatchOutcome, make_client, rate_limit_hook, run_batch
from mosdata_health.linter.runner import run_all_rules
from mosdata_health.models import Dataset, HealthCheckResult


def make_result(dataset_id: str, *, healthy: bool = True) -> HealthCheckResult:
    dataset = Dataset(id=dataset_id, title=f"Dataset {dataset_id}", owner="ДТИ")
    raw = make_raw(rows_payload(ROWS_JSON))
    issues = run_all_rules(raw, dataset)
    return HealthCheckResult(dataset=dataset, raw=raw, issues=issues, is_healthy=healthy)


class TestRateLimiting:
    async def test_hook_acquires_from_limiter(self) -> None:
        calls: list[int] = []

        class FakeLimiter:
            async def acquire(self) -> None:
                calls.append(1)

        hook = rate_limit_hook(FakeLimiter())  # type: ignore[arg-type]
        await hook(httpx.Request("GET", "https://example.test/x"))
        assert calls == [1]

    async def test_make_client_installs_request_hook(self) -> None:
        async with make_client(min_interval=0.0) as client:
            assert isinstance(client, httpx.AsyncClient)
            assert len(client.event_hooks["request"]) == 1


class TestRunBatch:
    async def test_checks_every_dataset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def fake_check(client: httpx.AsyncClient, dataset_id: str) -> HealthCheckResult:
            return make_result(dataset_id, healthy=dataset_id != "2")

        monkeypatch.setattr(pipeline, "run_check", fake_check)
        async with httpx.AsyncClient() as client:
            outcome = await run_batch(client, ["1", "2", "3"], concurrency=2)

        assert [r.dataset.id for r in outcome.results] == ["1", "2", "3"]
        assert outcome.failures == []
        assert outcome.total == 3
        assert outcome.healthy_count == 2
        assert outcome.unhealthy_count == 1

    async def test_failure_is_isolated(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def fake_check(client: httpx.AsyncClient, dataset_id: str) -> HealthCheckResult:
            if dataset_id == "2":
                raise RuntimeError("no published release file")
            return make_result(dataset_id)

        monkeypatch.setattr(pipeline, "run_check", fake_check)
        async with httpx.AsyncClient() as client:
            outcome = await run_batch(client, ["1", "2"], concurrency=2)

        assert [r.dataset.id for r in outcome.results] == ["1"]
        assert len(outcome.failures) == 1
        assert outcome.failures[0].dataset_id == "2"
        assert "RuntimeError: no published release file" in outcome.failures[0].error
        assert outcome.total == 2

    async def test_transient_error_is_retried(self, monkeypatch: pytest.MonkeyPatch) -> None:
        attempts = {"1": 0}

        async def fake_check(client: httpx.AsyncClient, dataset_id: str) -> HealthCheckResult:
            attempts[dataset_id] += 1
            if attempts[dataset_id] < 2:
                raise httpx.ConnectError("no route")
            return make_result(dataset_id)

        async def sleep(delay: float) -> None:
            pass

        monkeypatch.setattr(pipeline, "run_check", fake_check)
        async with httpx.AsyncClient() as client:
            outcome = await run_batch(client, ["1"], attempts=2, sleep=sleep)

        assert len(outcome.results) == 1
        assert attempts["1"] == 2

    async def test_concurrency_is_bounded(self, monkeypatch: pytest.MonkeyPatch) -> None:
        active = 0
        peak = 0

        async def fake_check(client: httpx.AsyncClient, dataset_id: str) -> HealthCheckResult:
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.01)
            active -= 1
            return make_result(dataset_id)

        monkeypatch.setattr(pipeline, "run_check", fake_check)
        async with httpx.AsyncClient() as client:
            await run_batch(client, [str(i) for i in range(8)], concurrency=3)

        assert peak == 3

    async def test_concurrency_must_be_positive(self) -> None:
        async with httpx.AsyncClient() as client:
            with pytest.raises(ValueError, match="concurrency"):
                await run_batch(client, [], concurrency=0)

    def test_outcome_defaults(self) -> None:
        outcome = BatchOutcome()
        assert outcome.total == 0
        assert outcome.healthy_count == 0
        assert outcome.unhealthy_count == 0

    def test_module_constants(self) -> None:
        assert batch_module.BATCH_CONCURRENCY >= 1
        assert DATASET_ID
