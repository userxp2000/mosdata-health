"""Fetcher layer: download the dataset file and capture response metadata.

The release file is served as a ZIP archive from data-v2.mos.ru and contains a
single JSON member. The archive is unpacked here so that the linter always sees
the JSON text, whatever the transport format was.
"""

from __future__ import annotations

import io
import time
import zipfile

import httpx

from mosdata_health.config import FILE_HEADERS
from mosdata_health.models import Dataset, RawResponse


async def fetch_dataset_data(client: httpx.AsyncClient, dataset: Dataset) -> RawResponse:
    """Download the dataset file and measure the response.

    Args:
        client: Shared HTTP client, opened by the caller.
        dataset: Normalized dataset with a direct ``json_url``.

    Returns:
        ``RawResponse`` whose ``payload`` holds JSON text (unzipped when needed).

    Raises:
        httpx.HTTPStatusError: If the URL returns a non-2xx status.
        httpx.TimeoutException: If the request exceeds the download timeout.
    """
    start = time.perf_counter()
    resp = await client.get(dataset.json_url, headers=FILE_HEADERS)
    elapsed_ms = (time.perf_counter() - start) * 1000

    content_type = resp.headers.get("content-type")
    content_length = resp.headers.get("content-length")

    payload, inner_name, is_json = _unwrap(resp)

    return RawResponse(
        dataset_id=dataset.id,
        http_status=resp.status_code,
        content_type=content_type,
        content_length=int(content_length) if content_length and content_length.isdigit() else None,
        response_time_ms=elapsed_ms,
        payload=payload,
        is_json_content_type=is_json,
        inner_name=inner_name,
    )


def _unwrap(resp: httpx.Response) -> tuple[str, str | None, bool]:
    """Return ``(payload, inner_name, is_json)`` for either a ZIP or a plain body.

    A ZIP is decoded as UTF-8 with BOM handling, because releases have been seen
    both with and without a byte-order mark.
    """
    content_type = (resp.headers.get("content-type") or "").lower()

    if zipfile.is_zipfile(io.BytesIO(resp.content)):
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            names = zf.namelist()
            if not names:
                return "", None, False
            inner = names[0]
            return zf.read(names[0]).decode("utf-8-sig"), inner, True

    if "json" in content_type:
        return resp.text, None, True

    # Not JSON and not a ZIP: keep the raw text so the linter can report it.
    return resp.text, None, "json" in content_type
