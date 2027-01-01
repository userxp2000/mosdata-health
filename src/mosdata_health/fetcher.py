"""Fetcher layer: download the dataset file and capture response metadata.

The release file is served as a ZIP archive from data-v2.mos.ru and contains a
single JSON member. The download is streamed to a temporary file in fixed-size
chunks, so memory use does not grow with the dataset size. Payloads up to
``STREAM_THRESHOLD_BYTES`` are loaded into memory for convenience; larger ones
stay on disk and are linted with the streaming JSON reader.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import time
import zipfile
from pathlib import Path

import httpx

from mosdata_health.config import (
    DOWNLOAD_CHUNK_BYTES,
    FILE_HEADERS,
    STREAM_THRESHOLD_BYTES,
)
from mosdata_health.models import Dataset, RawResponse


async def fetch_dataset_data(
    client: httpx.AsyncClient,
    dataset: Dataset,
    *,
    threshold_bytes: int = STREAM_THRESHOLD_BYTES,
) -> RawResponse:
    """Download the dataset file and measure the response.

    Args:
        client: Shared HTTP client, opened by the caller.
        dataset: Normalized dataset with a direct ``json_url``.
        threshold_bytes: Payloads above this size stay on disk (``payload_path``).

    Returns:
        ``RawResponse`` whose ``payload`` holds JSON text (unzipped when needed),
        or whose ``payload_path`` points at a temporary file for large bodies.

    Raises:
        httpx.TimeoutException: If the request exceeds the download timeout.
    """
    start = time.perf_counter()
    fd, raw_path = tempfile.mkstemp(prefix="mosdata-", suffix=".download")
    os.close(fd)
    download_path = Path(raw_path)

    try:
        async with client.stream("GET", dataset.json_url, headers=FILE_HEADERS) as resp:
            # Local temp-file writes are blocking by design: one chunk at a time.
            with download_path.open("wb") as sink:  # noqa: ASYNC230
                async for chunk in resp.aiter_bytes(DOWNLOAD_CHUNK_BYTES):
                    sink.write(chunk)
            status = resp.status_code
            content_type = resp.headers.get("content-type")
            content_length = resp.headers.get("content-length")

        elapsed_ms = (time.perf_counter() - start) * 1000
        measured_bytes = download_path.stat().st_size
        payload, inner_name, is_json, payload_path = _extract(
            download_path, content_type, threshold_bytes
        )
    finally:
        download_path.unlink(missing_ok=True)

    return RawResponse(
        dataset_id=dataset.id,
        http_status=status,
        content_type=content_type,
        content_length=(
            int(content_length) if content_length and content_length.isdigit() else measured_bytes
        ),
        response_time_ms=elapsed_ms,
        payload=payload,
        is_json_content_type=is_json,
        inner_name=inner_name,
        payload_path=payload_path,
    )


def _extract(
    path: Path, content_type: str | None, threshold_bytes: int
) -> tuple[str, str | None, bool, Path | None]:
    """Return ``(payload, inner_name, is_json, payload_path)`` for a downloaded file.

    A ZIP is unpacked member by member; a ZIP member is decoded as UTF-8 with
    BOM handling, because releases have been seen both with and without a
    byte-order mark.
    """
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if not names:
                return "", None, False, None
            inner = names[0]
            extracted = path.with_name(path.name + ".member")
            with archive.open(inner) as source, extracted.open("wb") as sink:
                shutil.copyfileobj(source, sink, DOWNLOAD_CHUNK_BYTES)
            payload, payload_path = _load_or_keep(extracted, threshold_bytes)
            return payload, inner, True, payload_path

    if "json" in (content_type or "").lower():
        payload, payload_path = _load_or_keep(path, threshold_bytes)
        return payload, None, True, payload_path

    # Not JSON and not a ZIP: keep the raw text so the linter can report it.
    return path.read_text(encoding="utf-8", errors="replace"), None, False, None


def _load_or_keep(path: Path, threshold_bytes: int) -> tuple[str, Path | None]:
    """Read a small payload into memory, or keep a large one on disk."""
    if path.stat().st_size <= threshold_bytes:
        text = path.read_text(encoding="utf-8-sig")
        path.unlink(missing_ok=True)
        return text, None
    kept = path.with_name(path.name + ".payload")
    path.replace(kept)
    return "", kept
