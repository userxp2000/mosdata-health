"""Tests for the popularity ranking layer."""

from __future__ import annotations

from typing import ClassVar

import httpx
import pytest

from mosdata_health.models import CatalogEntry
from mosdata_health.popularity import (
    fetch_download_counts,
    parse_download_count,
    select_top_by_downloads,
)

DATASET_URL = "https://data.mos.ru/api/v2/odata/datasets"


def client_for(counts: dict[str, object], *, broken: set[str] | None = None) -> httpx.AsyncClient:
    """Mock metadata responses carrying ``stat.numberDownloads``."""

    broken = broken or set()

    def handler(request: httpx.Request) -> httpx.Response:
        dataset_id = request.url.path.rsplit("/", 1)[-1]
        if dataset_id in broken:
            return httpx.Response(500, headers={"content-type": "application/json"}, json={})
        count = counts.get(dataset_id)
        payload = {"stat": {"numberDownloads": count}} if count is not None else {"stat": {}}
        return httpx.Response(200, headers={"content-type": "application/json"}, json=payload)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


class TestParseDownloadCount:
    @pytest.mark.parametrize(
        ("payload", "expected"),
        [
            ({"stat": {"numberDownloads": 42}}, 42),
            ({"stat": {"numberDownloads": 0}}, 0),
            ({"stat": {"numberDownloads": -5}}, 0),
            ({"stat": {"numberDownloads": "100"}}, 0),
            ({"stat": {"numberDownloads": True}}, 0),
            ({"stat": None}, 0),
            ({"stat": []}, 0),
            ({}, 0),
            (None, 0),
            ("text", 0),
            ([], 0),
        ],
    )
    def test_values(self, payload: object, expected: int) -> None:
        assert parse_download_count(payload) == expected


class TestFetchDownloadCounts:
    async def test_reads_counters(self) -> None:
        async with client_for({"1": 10, "2": 20}) as http:
            counts = await fetch_download_counts(http, ["1", "2"], concurrency=2)
        assert counts == {"1": 10, "2": 20}

    async def test_missing_counter_is_zero(self) -> None:
        async with client_for({}) as http:
            counts = await fetch_download_counts(http, ["7"])
        assert counts == {"7": 0}

    async def test_http_error_is_zero(self) -> None:
        async with client_for({"1": 5}, broken={"2"}) as http:
            counts = await fetch_download_counts(http, ["1", "2"], concurrency=2)
        assert counts == {"1": 5, "2": 0}

    async def test_non_json_body_is_zero(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, headers={"content-type": "text/html"}, content="<html></html>"
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            counts = await fetch_download_counts(http, ["9"])
        assert counts == {"9": 0}

    async def test_empty_input(self) -> None:
        async with client_for({}) as http:
            assert await fetch_download_counts(http, []) == {}


class TestSelectTopByDownloads:
    ENTRIES: ClassVar[list[CatalogEntry]] = [
        CatalogEntry(id="1", title="a"),
        CatalogEntry(id="2", title="b"),
        CatalogEntry(id="3", title="c"),
    ]

    def test_orders_by_count_desc(self) -> None:
        counts = {"1": 5, "2": 100, "3": 50}
        top = select_top_by_downloads(self.ENTRIES, counts, 2)
        assert [entry.id for entry in top] == ["2", "3"]

    def test_ties_break_by_id(self) -> None:
        counts = {"1": 0, "2": 0, "3": 0}
        top = select_top_by_downloads(self.ENTRIES, counts, 3)
        assert [entry.id for entry in top] == ["1", "2", "3"]

    def test_unknown_ids_count_as_zero(self) -> None:
        top = select_top_by_downloads(self.ENTRIES, {}, 1)
        assert [entry.id for entry in top] == ["1"]

    def test_limit_zero_is_empty(self) -> None:
        assert select_top_by_downloads(self.ENTRIES, {"1": 1}, 0) == []

    def test_limit_larger_than_catalog(self) -> None:
        assert len(select_top_by_downloads(self.ENTRIES, {}, 99)) == 3
