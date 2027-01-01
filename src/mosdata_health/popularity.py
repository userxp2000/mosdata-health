"""Popularity ranking: pick datasets by the portal's download counter.

The catalog export (``/api/v2/odataExports/datasets``) carries no metrics — only
identifier, title and manifest link. Download counts live in the per-dataset
metadata at ``stat.numberDownloads``::

    {"stat": {"rating": 4.1, "numberView": 36821, "numberDownloads": 3932}}

Ranking therefore needs one lightweight metadata request per dataset (~10 KB
each), which is cheap enough to do for the whole catalog.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence

import httpx

from mosdata_health.config import BATCH_CONCURRENCY, DATASET_URL, JSON_HEADERS
from mosdata_health.models import CatalogEntry

logger = logging.getLogger(__name__)


def parse_download_count(payload: object) -> int:
    """Read ``stat.numberDownloads`` from a dataset metadata payload.

    Returns ``0`` for missing, malformed or non-positive values: datasets
    without a counter are simply the least popular.
    """
    if not isinstance(payload, dict):
        return 0
    stat = payload.get("stat")
    if not isinstance(stat, dict):
        return 0
    value = stat.get("numberDownloads")
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


async def fetch_download_counts(
    client: httpx.AsyncClient,
    dataset_ids: Sequence[str],
    *,
    concurrency: int = BATCH_CONCURRENCY,
) -> dict[str, int]:
    """Fetch download counters for every dataset ID, bounded by a semaphore.

    Errors are not fatal: a dataset whose metadata cannot be read gets ``0``,
    so a single broken entry never aborts the ranking.
    """
    semaphore = asyncio.Semaphore(concurrency)

    async def one(dataset_id: str) -> tuple[str, int]:
        async with semaphore:
            url = DATASET_URL.format(dataset_id=dataset_id)
            try:
                resp = await client.get(url, headers=JSON_HEADERS)
                resp.raise_for_status()
                count = parse_download_count(resp.json())
            except (httpx.HTTPError, ValueError) as e:
                logger.debug("No download counter for dataset %s: %s", dataset_id, e)
                return dataset_id, 0
            logger.debug("Dataset %s: %s downloads", dataset_id, count)
            return dataset_id, count

    pairs = await asyncio.gather(*(one(dataset_id) for dataset_id in dataset_ids))
    return dict(pairs)


def select_top_by_downloads(
    entries: Sequence[CatalogEntry], counts: dict[str, int], limit: int
) -> list[CatalogEntry]:
    """Order catalog entries by downloads (desc), breaking ties by dataset ID."""
    ranked = sorted(entries, key=lambda entry: (-counts.get(entry.id, 0), entry.id))
    return ranked[:limit] if limit > 0 else []
