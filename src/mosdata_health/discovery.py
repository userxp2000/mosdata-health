"""Discovery layer: fetch dataset metadata from the data.mos.ru catalog.

Reverse-engineered facts encoded here (see docs/api-notes.md):
- the working base path is ``/api/v2/odata``, not ``/api/v1/opendata``;
- the portal returns HTTP 200 with its HTML shell for any unknown path, so the
  Content-Type header is the only reliable success signal;
- dates are ``DD.MM.YYYY HH:MM:SS``, not ISO 8601;
- there is no short owner code, only the long ``generalInfo.oiv.name``;
- the actual data lives in a ZIP archive on a second host (data-v2.mos.ru), and
  the URLs of the release files come from the export manifest.
"""

from __future__ import annotations

import json
from datetime import datetime

import httpx
from pydantic import ValidationError

from mosdata_health.config import (
    DATASET_RELEASES_URL,
    DATASET_URL,
    EXPORT_META_URL,
    JSON_HEADERS,
)
from mosdata_health.models import Dataset, MosApiResponse
from mosdata_health.owners import normalize_owner

# data.mos.ru formats dates as "23.10.2026 00:00:38" or "04.10.2021".
_DATE_FORMATS = ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y")


async def fetch_dataset_metadata(client: httpx.AsyncClient, dataset_id: str) -> Dataset:
    """Fetch metadata for one dataset and normalize it into the internal model.

    Args:
        client: Shared HTTP client, opened by the caller.
        dataset_id: Numeric ID from data.mos.ru, e.g. ``"62743"``.

    Returns:
        Normalized ``Dataset``. ``json_url`` is empty when the manifest cannot be read.

    Raises:
        httpx.HTTPStatusError: If the catalog API returns a non-2xx status.
        RuntimeError: If the response is not JSON or does not match the expected shape.
    """
    raw = await fetch_json(
        client, DATASET_URL.format(dataset_id=dataset_id), f"dataset {dataset_id}"
    )

    try:
        parsed = MosApiResponse.model_validate(raw)
    except ValidationError as e:
        raise RuntimeError(
            f"Unexpected API shape for dataset {dataset_id}. "
            f"This is a documentation gap worth reporting. Details: {e}"
        ) from e

    manifest_url = EXPORT_META_URL + f"?id={dataset_id}&format=json"
    json_url = await _latest_release_url(client, dataset_id)

    release = parsed.release
    return Dataset(
        id=str(dataset_id),
        title=parsed.generalInfo.fullName,
        title_en=parsed.generalInfo.fullNameEn,
        owner=normalize_owner(parsed.generalInfo.oiv.name),
        owner_long=parsed.generalInfo.oiv.name,
        ident_name=parsed.generalInfo.identNumber.identName,
        json_url=json_url,
        manifest_url=manifest_url,
        version=parsed.actualData.versionNum,
        release_num=release.releaseNum if release else parsed.actualData.releaseNum,
        row_count=release.cntObjects if release else None,
        columns=parsed.version.tech_names,
        publication_status=parsed.generalInfo.publicationStatusTagId,
        format="json",
        updated_at=parse_mos_date(
            (release.createDate if release else "") or parsed.actualData.releaseOpenDate
        ),
    )


async def fetch_releases(client: httpx.AsyncClient, dataset_id: str) -> list[dict[str, object]]:
    """Fetch the release history of a dataset (newest first)."""
    raw = await fetch_json(
        client, DATASET_RELEASES_URL.format(dataset_id=dataset_id), f"dataset {dataset_id}"
    )
    return raw if isinstance(raw, list) else []


async def fetch_json(client: httpx.AsyncClient, url: str, label: str) -> object:
    """GET a URL and require a JSON body, guarding against the SPA HTML fallback."""
    resp = await client.get(url, headers=JSON_HEADERS)
    resp.raise_for_status()

    content_type = resp.headers.get("content-type", "")
    if "json" in content_type.lower():
        return resp.json()

    # The portal sometimes serves valid JSON as ``application/octet-stream``
    # (observed on the catalog export). Sniff the body instead of trusting the
    # header; the SPA HTML fallback still fails to parse and is reported below.
    try:
        return json.loads(resp.text)
    except ValueError:
        raise RuntimeError(
            f"Catalog endpoint for {label} returned {content_type or 'no content-type'} "
            f"instead of JSON (HTTP {resp.status_code}). The SPA answers unknown paths with 200 + HTML; "
            "check the path against docs/api-notes.md."
        ) from None


async def _latest_release_url(client: httpx.AsyncClient, dataset_id: str) -> str:
    """Read the export manifest and return the URL of the newest release file.

    The manifest is the only place where direct data URLs are published. It is a
    DCAT-like document: ``data[]`` holds one entry per release, newest first, and
    each entry points at a ZIP archive on data-v2.mos.ru.
    """
    try:
        resp = await client.get(
            EXPORT_META_URL + f"?id={dataset_id}&format=json", headers=JSON_HEADERS
        )
        resp.raise_for_status()
        manifest = resp.json()
    except (httpx.HTTPError, ValueError):
        return ""

    if not isinstance(manifest, dict):
        return ""

    entries = manifest.get("data")
    if not isinstance(entries, list) or not entries:
        return ""

    first = entries[0]
    return first.get("source", "") if isinstance(first, dict) else ""


def parse_mos_date(value: str) -> datetime | None:
    """Parse a data.mos.ru date, which is not ISO 8601.

    Returns ``None`` when the value is missing or malformed.
    """
    if not value:
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None
