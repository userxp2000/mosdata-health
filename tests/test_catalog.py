"""Tests for the catalog export layer."""

from __future__ import annotations

import json

import httpx
import pytest

from mosdata_health.catalog import fetch_catalog, parse_dataset_id

CATALOG = {
    "meta": [
        {
            "identifier": "7710878000-WiFivbibliotekah",
            "title": "Wi-Fi в библиотеках",
            "link": "https://data.mos.ru/api/v2/odata/export/meta?id=60788&format=json",
            "format": "json",
        },
        {
            "identifier": "7710878000-WiFivkinoteatrah",
            "title": "Wi-Fi в кинотеатрах",
            "link": "https://data.mos.ru/api/v2/odata/export/meta?id=60789&format=json",
            "format": "json",
        },
    ],
    "standardversion": "https://data.gov.ru/...",
}


def client_for(
    payload: object, *, content_type: str = "application/json", raw: str | None = None
) -> httpx.AsyncClient:
    body = (
        raw.encode("utf-8")
        if raw is not None
        else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": content_type}, content=body)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


class TestParseDatasetId:
    def test_first_query_param(self) -> None:
        link = "https://data.mos.ru/api/v2/odata/export/meta?id=60788&format=json"
        assert parse_dataset_id(link) == "60788"

    def test_second_query_param(self) -> None:
        assert parse_dataset_id("https://x.test/meta?format=json&id=42") == "42"

    def test_missing_id(self) -> None:
        assert parse_dataset_id("https://x.test/meta?format=json") is None


class TestFetchCatalog:
    async def test_parses_entries(self) -> None:
        async with client_for(CATALOG) as http:
            entries = await fetch_catalog(http)

        assert [e.id for e in entries] == ["60788", "60789"]
        assert entries[0].title == "Wi-Fi в библиотеках"
        assert entries[0].identifier == "7710878000-WiFivbibliotekah"
        assert entries[0].manifest_url.endswith("id=60788&format=json")

    async def test_skips_malformed_entries(self) -> None:
        payload = {
            "meta": [
                "garbage",
                {"title": "no link"},
                {"link": 123},
                {"link": "https://x.test/meta?format=json"},
                {"link": "https://x.test/meta?id=1&format=json", "title": 5, "identifier": None},
            ]
        }
        async with client_for(payload) as http:
            entries = await fetch_catalog(http)

        assert len(entries) == 1
        assert entries[0].id == "1"
        assert entries[0].title == ""
        assert entries[0].identifier == ""

    async def test_missing_meta_raises(self) -> None:
        async with client_for({"standardversion": "x"}) as http:
            with pytest.raises(RuntimeError, match="meta"):
                await fetch_catalog(http)

    async def test_html_response_raises(self) -> None:
        async with client_for(
            {}, content_type="text/html", raw="<!DOCTYPE html><html></html>"
        ) as http:
            with pytest.raises(RuntimeError, match="instead of JSON"):
                await fetch_catalog(http)

    async def test_octet_stream_json_is_accepted(self) -> None:
        # The portal serves valid JSON as application/octet-stream (observed live).
        async with client_for(CATALOG, content_type="application/octet-stream") as http:
            entries = await fetch_catalog(http)
        assert [e.id for e in entries] == ["60788", "60789"]
