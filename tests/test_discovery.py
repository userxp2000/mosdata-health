"""Tests for the discovery layer, with the network replaced by a mock transport."""

from __future__ import annotations

import json

import httpx
import pytest
from conftest import DATASET_ID, DATASET_JSON, DECLARED_COLUMNS, MANIFEST_JSON

from mosdata_health.discovery import fetch_dataset_metadata, fetch_releases, parse_mos_date
from mosdata_health.models import MosApiResponse


def transport(
    dataset_body: str, manifest_body: str, *, manifest_status: int = 200
) -> httpx.MockTransport:
    """Mock the two endpoints discovery talks to."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(f"/datasets/{DATASET_ID}"):
            # The real portal serves its SPA shell as text/html with status 200.
            content_type = "text/html" if dataset_body.startswith("<") else "application/json"
            return httpx.Response(200, headers={"content-type": content_type}, content=dataset_body)
        if request.url.path.endswith("/datasets/" + DATASET_ID + "/releases"):
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                content=json.dumps([{"releaseNum": 36, "cntObjects": 6756}]),
            )
        if request.url.path.endswith("/export/meta"):
            return httpx.Response(
                manifest_status,
                headers={"content-type": "application/json"},
                content=manifest_body,
            )
        return httpx.Response(404, headers={"content-type": "application/json"}, json={})

    return httpx.MockTransport(handler)


def client(
    dataset_body: str | None = None,
    manifest_body: str | None = None,
    *,
    manifest_status: int = 200,
) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=transport(
            dataset_body or json.dumps(DATASET_JSON, ensure_ascii=False),
            manifest_body or json.dumps(MANIFEST_JSON, ensure_ascii=False),
            manifest_status=manifest_status,
        )
    )


class TestParseMosDate:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("23.10.2026 00:00:38", (2026, 10, 23, 0, 0, 38)),
            ("04.10.2021", (2021, 10, 4, 0, 0, 0)),
        ],
    )
    def test_known_formats(self, value: str, expected: tuple[int, ...]) -> None:
        parsed = parse_mos_date(value)
        assert parsed is not None
        assert (
            parsed.year,
            parsed.month,
            parsed.day,
            parsed.hour,
            parsed.minute,
            parsed.second,
        ) == (expected)

    @pytest.mark.parametrize("value", ["", "not a date", "2026-10-23T00:00:00+03:00"])
    def test_unparseable_returns_none(self, value: str) -> None:
        assert parse_mos_date(value) is None


class TestModel:
    def test_parses_real_shape(self) -> None:
        parsed = MosApiResponse.model_validate(DATASET_JSON)
        assert parsed.generalInfo.fullName.startswith("Пассажиропоток")
        assert parsed.generalInfo.identNumber.identName == "PTMMS"
        assert parsed.actualData.releaseNum == 36
        assert parsed.version.tech_names == DECLARED_COLUMNS
        assert parsed.release is not None
        assert parsed.release.cntObjects == 6756

    def test_unknown_fields_are_ignored(self) -> None:
        parsed = MosApiResponse.model_validate({"generalInfo": {"somethingNew": 1}, "extra": True})
        assert parsed.generalInfo.fullName == ""


class TestFetchDatasetMetadata:
    async def test_normalizes_metadata(self) -> None:
        async with client() as http:
            dataset = await fetch_dataset_metadata(http, DATASET_ID)

        assert dataset.id == DATASET_ID
        assert dataset.owner == "ДТИ"
        assert dataset.ident_name == "PTMMS"
        assert dataset.release_num == 36
        assert dataset.row_count == 6756
        assert dataset.version == 1
        assert dataset.columns == DECLARED_COLUMNS
        assert dataset.json_url == MANIFEST_JSON["data"][0]["source"]
        assert dataset.updated_at is not None
        assert dataset.updated_at.year == 2026

    async def test_spa_html_fallback_is_reported_clearly(self) -> None:
        html = "<!DOCTYPE html><html></html>"
        async with client(dataset_body=html) as http:
            with pytest.raises(RuntimeError, match="instead of JSON"):
                await fetch_dataset_metadata(http, DATASET_ID)

    async def test_unexpected_shape_raises_documentation_gap(self) -> None:
        # JSON, but version.attributes has the wrong type.
        broken = json.dumps({"version": {"attributes": "oops"}})
        async with client(dataset_body=broken) as http:
            with pytest.raises(RuntimeError, match="Unexpected API shape"):
                await fetch_dataset_metadata(http, DATASET_ID)

    async def test_missing_manifest_leaves_url_empty(self) -> None:
        async with client(manifest_body="{}") as http:
            dataset = await fetch_dataset_metadata(http, DATASET_ID)
        assert dataset.json_url == ""

    async def test_manifest_not_a_dict_leaves_url_empty(self) -> None:
        async with client(manifest_body="[]") as http:
            dataset = await fetch_dataset_metadata(http, DATASET_ID)
        assert dataset.json_url == ""

    async def test_manifest_http_error_leaves_url_empty(self) -> None:
        async with client(manifest_body="{}", manifest_status=500) as http:
            dataset = await fetch_dataset_metadata(http, DATASET_ID)
        assert dataset.json_url == ""

    async def test_manifest_invalid_json_leaves_url_empty(self) -> None:
        async with client(manifest_body="not json at all") as http:
            dataset = await fetch_dataset_metadata(http, DATASET_ID)
        assert dataset.json_url == ""

    async def test_unknown_owner_becomes_unknown(self) -> None:
        payload = json.loads(json.dumps(DATASET_JSON, ensure_ascii=False))
        payload["generalInfo"]["oiv"]["name"] = "Новая организация"
        async with client(dataset_body=json.dumps(payload, ensure_ascii=False)) as http:
            dataset = await fetch_dataset_metadata(http, DATASET_ID)
        assert dataset.owner == "UNKNOWN"


class TestFetchReleases:
    async def test_returns_release_list(self) -> None:
        async with client() as http:
            releases = await fetch_releases(http, DATASET_ID)
        assert releases == [{"releaseNum": 36, "cntObjects": 6756}]
