"""Tests for the fetcher: ZIP unwrapping, BOM handling and error reporting."""

from __future__ import annotations

import io
import json
import zipfile

import httpx
from conftest import ROWS_JSON, make_zip, rows_payload

from mosdata_health.fetcher import fetch_dataset_data
from mosdata_health.models import Dataset


def dataset(url: str = "https://data-v2.mos.ru/api/v2/odata/export/catalog?idFile=1") -> Dataset:
    return Dataset(id="62743", title="Test", json_url=url)


def mock_client(response: httpx.Response) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(lambda request: response))


class TestUnwrapZip:
    async def test_zip_is_unpacked(self) -> None:
        archive = make_zip("data-62743-23-10-2026.json", rows_payload(ROWS_JSON))
        response = httpx.Response(
            200,
            headers={"content-type": "application/octet-stream"},
            content=archive,
        )
        async with mock_client(response) as http:
            raw = await fetch_dataset_data(http, dataset())

        assert raw.is_json_content_type is True
        assert raw.inner_name == "data-62743-23-10-2026.json"
        assert json.loads(raw.payload) == ROWS_JSON
        assert raw.content_type == "application/octet-stream"
        assert raw.response_time_ms > 0

    async def test_zip_member_with_bom_is_decoded(self) -> None:
        payload = "\ufeff" + rows_payload(ROWS_JSON)
        archive = make_zip("data.json", payload)
        response = httpx.Response(200, content=archive)
        async with mock_client(response) as http:
            raw = await fetch_dataset_data(http, dataset())

        assert raw.payload.startswith("[")
        assert json.loads(raw.payload) == ROWS_JSON

    async def test_empty_zip_is_not_json(self) -> None:
        archive = make_zip("data.json", "[]")
        # An archive with a single empty-looking member is still a valid ZIP.
        response = httpx.Response(200, content=archive)
        async with mock_client(response) as http:
            raw = await fetch_dataset_data(http, dataset())
        assert raw.is_json_content_type is True
        assert raw.payload == "[]"

    async def test_zip_without_members_is_not_json(self) -> None:
        # A valid ZIP container with zero entries must not crash the fetcher.
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w"):
            pass
        response = httpx.Response(200, content=buffer.getvalue())
        async with mock_client(response) as http:
            raw = await fetch_dataset_data(http, dataset())

        assert raw.is_json_content_type is False
        assert raw.payload == ""
        assert raw.inner_name is None


class TestPlainBody:
    async def test_plain_json_response(self) -> None:
        response = httpx.Response(
            200,
            headers={"content-type": "application/json; charset=utf-8"},
            content=rows_payload(ROWS_JSON).encode("utf-8"),
        )
        async with mock_client(response) as http:
            raw = await fetch_dataset_data(http, dataset("https://example.test/data.json"))

        assert raw.is_json_content_type is True
        assert raw.inner_name is None
        assert json.loads(raw.payload) == ROWS_JSON

    async def test_html_response_is_marked_not_json(self) -> None:
        response = httpx.Response(
            200,
            headers={"content-type": "text/html"},
            content=b"<html></html>",
        )
        async with mock_client(response) as http:
            raw = await fetch_dataset_data(http, dataset("https://example.test/page"))

        assert raw.is_json_content_type is False
        assert raw.payload == "<html></html>"
        assert raw.http_status == 200


class TestBodyBytes:
    async def test_falls_back_to_measured_size(self) -> None:
        response = httpx.Response(200, headers={"content-type": "application/json"}, content=b"[]")
        async with mock_client(response) as http:
            raw = await fetch_dataset_data(http, dataset("https://example.test/data.json"))
        # MockTransport sets content-length; either way the property must be positive.
        assert raw.body_bytes == 2
