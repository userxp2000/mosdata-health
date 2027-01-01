"""Pipeline: discovery -> fetch -> lint -> ``HealthCheckResult``.

Kept free of console output so that both the single-dataset CLI command and the
batch runner can share it.
"""

from __future__ import annotations

import httpx

from mosdata_health.discovery import fetch_dataset_metadata
from mosdata_health.fetcher import fetch_dataset_data
from mosdata_health.linter.runner import run_all_rules
from mosdata_health.models import HealthCheckResult


async def run_check(client: httpx.AsyncClient, dataset_id: str) -> HealthCheckResult:
    """Check one dataset using a shared HTTP client.

    Raises:
        httpx.HTTPError: On network failures.
        RuntimeError: When the dataset has no published release file or the API
            returns an unexpected shape.
    """
    dataset = await fetch_dataset_metadata(client, dataset_id)
    if not dataset.json_url:
        raise RuntimeError(
            f"Dataset {dataset_id} has no published release file in its export manifest."
        )

    raw = await fetch_dataset_data(client, dataset)
    try:
        issues = run_all_rules(raw, dataset)
    finally:
        raw.cleanup()

    return HealthCheckResult(
        dataset=dataset,
        raw=raw,
        issues=issues,
        is_healthy=not any(i.severity == "error" for i in issues),
    )
