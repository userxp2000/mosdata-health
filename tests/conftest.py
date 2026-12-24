"""Shared fixtures for the test suite.

All network calls are replaced by ``httpx.MockTransport``; the payloads are shaped
like real data.mos.ru responses but contain no personal data of the responsible
persons that the catalog returns.
"""

from __future__ import annotations

import io
import json
import zipfile

import pytest

from mosdata_health.models import Dataset, RawResponse

DATASET_ID = "62743"

# Minimal shape of GET /api/v2/odata/datasets/62743 (personal fields omitted).
DATASET_JSON = {
    "generalInfo": {
        "fullName": "Пассажиропоток по станциям Московского метрополитена",
        "fullNameEn": "Passenger traffic at Moscow Metro stations",
        "publicationStatusTagId": "published",
        "identNumber": {"inn": "7704786030", "identName": "PTMMS"},
        "oiv": {
            "id": 1157,
            "name": "Департамент транспорта и развития дорожно-транспортной "
            "инфраструктуры города Москвы",
        },
    },
    "actualData": {"versionNum": 1, "releaseNum": 36},
    "version": {
        "versionNum": 1,
        "publicationStatusTagId": "actual",
        "publicationCatalogId": 115426,
        "attributes": [
            {"attrId": 1, "techName": "ID", "name": "Код"},
            {"attrId": 2, "techName": "NameOfStation", "name": "Станция"},
            {"attrId": 3, "techName": "Year", "name": "Год"},
            {"attrId": 4, "techName": "global_id", "name": "global_id"},
        ],
    },
    "release": {
        "releaseNum": 36,
        "createDate": "23.10.2026 00:00:38",
        "openDate": "23.10.2026 00:00:38",
        "publicationStatus": "actual",
        "cntObjects": 6756,
        "versionNum": 1,
    },
}

# Shape of GET /api/v2/odata/export/meta?id=...&format=json
MANIFEST_JSON = {
    "identifier": "7704786030-PTMMS",
    "title": "Пассажиропоток по станциям Московского метрополитена",
    "data": [
        {
            "source": "https://data-v2.mos.ru/api/v2/odata/export/catalog?idFile=40010611",
            "created": "2026-10-23",
        }
    ],
}

# Flat rows, as returned inside the release archive.
ROWS_JSON = [
    {
        "NameOfStation": "Митино",
        "Year": 2021,
        "global_id": 1138975996,
    }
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
        columns=["ID", "NameOfStation", "Year", "global_id"],
        publication_status="published",
    )


def make_raw(
    payload: str, *, content_type: str = "application/json", status: int = 200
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
    )


def make_zip(member_name: str, payload: str) -> bytes:
    """Create an in-memory ZIP archive with one JSON member."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(member_name, payload)
    return buffer.getvalue()


def rows_payload(rows: list[dict[str, object]]) -> str:
    return json.dumps(rows, ensure_ascii=False)
