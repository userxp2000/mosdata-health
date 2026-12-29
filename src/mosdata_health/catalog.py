"""Catalog layer: the full list of published datasets.

``GET /api/v2/odataExports/datasets?exportFormat=json`` returns the catalog
export (verified: 1248 entries)::

    {"meta": [{"identifier": "7710878000-WiFivbibliotekah",
               "title": "Wi-Fi в библиотеках",
               "link": "https://data.mos.ru/api/v2/odata/export/meta?id=60788&format=json",
               "format": "json"}],
     "standardversion": "https://data.gov.ru/..."}

The numeric dataset ID lives inside ``link``.
"""

from __future__ import annotations

import re

import httpx

from mosdata_health.config import CATALOG_URL
from mosdata_health.discovery import fetch_json
from mosdata_health.models import CatalogEntry

_ID_IN_LINK = re.compile(r"[?&]id=(\d+)")


def parse_dataset_id(link: str) -> str | None:
    """Extract the dataset ID from a manifest link, or ``None`` when absent."""
    match = _ID_IN_LINK.search(link)
    return match.group(1) if match else None


async def fetch_catalog(client: httpx.AsyncClient) -> list[CatalogEntry]:
    """Fetch every dataset listed in the catalog export.

    Returns:
        Catalog entries in catalog order. Entries without a usable manifest
        link are skipped.

    Raises:
        RuntimeError: If the response does not have the expected shape.
    """
    payload = await fetch_json(client, CATALOG_URL, "the dataset catalog")
    meta = payload.get("meta") if isinstance(payload, dict) else None
    if not isinstance(meta, list):
        raise RuntimeError(  # noqa: TRY004 - shape errors are RuntimeError across the package
            "Catalog export has no 'meta' list; the API shape may have changed."
        )

    entries: list[CatalogEntry] = []
    for item in meta:
        if not isinstance(item, dict):
            continue
        link = item.get("link")
        if not isinstance(link, str):
            continue
        dataset_id = parse_dataset_id(link)
        if dataset_id is None:
            continue
        title = item.get("title")
        identifier = item.get("identifier")
        entries.append(
            CatalogEntry(
                id=dataset_id,
                title=title if isinstance(title, str) else "",
                identifier=identifier if isinstance(identifier, str) else "",
                manifest_url=link,
            )
        )
    return entries
