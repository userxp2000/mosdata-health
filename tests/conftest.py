"""Shared fixtures for the test suite.

Payloads are loaded from ``tests/fixtures/``: they are real data.mos.ru responses
(dataset 62743), sanitized of personal data. Network calls are replaced by
``httpx.MockTransport``, so the suite runs offline.
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from mosdata_health.models import Dataset, RawResponse

DATASET_ID = "62743"
FIXTURES = Path(__file__).parent / "fixtures"

# Real GET /api/v2/odata/datasets/62743 response, PII stripped.
DATASET_JSON: dict[str, object] = json.loads(
    (FIXTURES / "62743_dataset.json").read_text(encoding="utf-8")
)

# Real GET /api/v2/odata/export/meta?id=62743&format=json response, PII stripped.
MANIFEST_JSON: dict[str, object] = json.loads(
    (FIXTURES / "62743_manifest.json").read_text(encoding="utf-8")
)

# First 50 rows of the real release archive.
ROWS_JSON: list[dict[str, object]] = json.loads(
    (FIXTURES / "62743_rows.json").read_text(encoding="utf-8")
)

# Columns declared by version.attributes of dataset 62743.
DECLARED_COLUMNS = [
    "ID",
    "NameOfStation",
    "Line",
    "Year",
    "Quarter",
    "IncomingPassengers",
    "OutgoingPassengers",
    "global_id",
]

# Rows in the legacy Cells shape.
CELLS_ROWS_JSON = [{"id": 1, "Cells": {"Station": "Сокольники", "Year": 2023}}]


@pytest.fixture
def dataset() -> Dataset:
    """Dataset whose declared columns include ID that the rows do not carry."""
    return Dataset(
        id=DATASET_ID,
        title="Пассажиропоток по станциям Московского метрополитена",
        owner="ДТИ",
        owner_long="Департамент транспорта и развития дорожно-транспортной инфраструктуры города Москвы",
        ident_name="PTMMS",
        json_url="https://data-v2.mos.ru/api/v2/odata/export/catalog?idFile=40010611",
        manifest_url="https://data.mos.ru/api/v2/odata/export/meta?id=62743&format=json",
        version=1,
        release_num=36,
        row_count=6756,
        columns=DECLARED_COLUMNS,
        publication_status="published",
    )


def make_raw(
    payload: str,
    *,
    content_type: str = "application/json",
    status: int = 200,
    payload_path: Path | None = None,
    inner_name: str | None = None,
) -> RawResponse:
    """Build a RawResponse the way the fetcher does."""
    return RawResponse(
        dataset_id=DATASET_ID,
        http_status=status,
        content_type=content_type,
        content_length=None,
        response_time_ms=12.5,
        payload=payload,
        is_json_content_type="json" in content_type.lower(),
        payload_path=payload_path,
        inner_name=inner_name,
    )


def make_zip(member_name: str, payload: str) -> bytes:
    """Create an in-memory ZIP archive with one JSON member."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(member_name, payload)
    return buffer.getvalue()


def rows_payload(rows: list[dict[str, object]]) -> str:
    return json.dumps(rows, ensure_ascii=False)
