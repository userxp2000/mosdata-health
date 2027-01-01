"""Tests for the streaming fetch path and file-backed rule scans.

Large payloads never live in memory as a whole: the fetcher keeps them on disk
(``payload_path``) and the rules read them with the streaming JSON reader.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
from conftest import ROWS_JSON, make_raw, make_zip, rows_payload

from mosdata_health.fetcher import fetch_dataset_data
from mosdata_health.linter.rules import (
    rule_mos_ru_cells_structure,
    rule_payload_must_be_valid_json,
    rule_payload_must_not_be_empty,
    rule_schema_columns_present,
)
from mosdata_health.models import Dataset, RawResponse


def dataset(url: str = "https://data-v2.mos.ru/api/v2/odata/export/catalog?idFile=1") -> Dataset:
    return Dataset(id="62743", title="Test", json_url=url)


def client_for(
    content: bytes, *, content_type: str = "application/octet-stream"
) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200, headers={"content-type": content_type}, content=content
            )
        )
    )


class TestStreamingFetch:
    async def test_small_payload_stays_in_memory(self) -> None:
        archive = make_zip("data.json", rows_payload(ROWS_JSON))
        async with client_for(archive) as http:
            raw = await fetch_dataset_data(http, dataset(), threshold_bytes=1024 * 1024)

        assert raw.payload_path is None
        assert raw.payload.startswith("[")
        assert json.loads(raw.payload) == ROWS_JSON
        assert raw.inner_name == "data.json"

    async def test_large_payload_stays_on_disk(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.chdir(tmp_path)
        archive = make_zip("data.json", rows_payload(ROWS_JSON))
        async with client_for(archive) as http:
            raw = await fetch_dataset_data(http, dataset(), threshold_bytes=10)

        assert raw.payload == ""
        assert raw.payload_path is not None
        assert raw.payload_path.exists()
        try:
            assert json.loads(raw.payload_path.read_text(encoding="utf-8")) == ROWS_JSON
            assert raw.inner_name == "data.json"
            raw.cleanup()
            assert not raw.payload_path.exists()
        finally:
            raw.cleanup()

    async def test_large_plain_json_stays_on_disk(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.chdir(tmp_path)
        body = rows_payload(ROWS_JSON).encode("utf-8")
        async with client_for(body, content_type="application/json") as http:
            raw = await fetch_dataset_data(http, dataset(), threshold_bytes=10)

        assert raw.payload_path is not None
        assert raw.is_json_content_type is True
        assert raw.inner_name is None
        raw.cleanup()

    async def test_measured_size_is_used_when_header_missing(self) -> None:
        archive = make_zip("data.json", rows_payload(ROWS_JSON))
        async with client_for(archive) as http:
            raw = await fetch_dataset_data(http, dataset())
        assert raw.content_length == len(archive)
        assert raw.body_bytes == len(archive)

    async def test_html_body_is_kept_as_text(self) -> None:
        async with client_for(b"<html>oops</html>", content_type="text/html") as http:
            raw = await fetch_dataset_data(http, dataset())

        assert raw.is_json_content_type is False
        assert raw.payload == "<html>oops</html>"
        assert raw.payload_path is None

    async def test_cleanup_without_file_is_a_noop(self) -> None:
        raw = make_raw("[]")
        raw.cleanup()
        assert raw.payload_path is None


class TestFileBackedRules:
    @staticmethod
    def file_raw(payload: str, *, content_type: str = "application/json") -> RawResponse:
        raw = make_raw("", content_type=content_type)
        raw.payload_path = Path("does-not-matter.json")
        return raw

    def test_rules_read_from_file(self, tmp_path: Path) -> None:
        path = tmp_path / "rows.json"
        path.write_text(rows_payload(ROWS_JSON), encoding="utf-8")
        raw = self.file_raw("")
        raw.payload_path = path

        assert rule_payload_must_be_valid_json(raw) == []
        assert rule_payload_must_not_be_empty(raw) == []
        assert "I001_FLAT_ROWS_PATTERN" in [i.code for i in rule_mos_ru_cells_structure(raw)]
        assert "ID" in rule_schema_columns_present(raw, ["ID"])[0].message

    def test_empty_file_array(self, tmp_path: Path) -> None:
        path = tmp_path / "rows.json"
        path.write_text("[]", encoding="utf-8")
        raw = self.file_raw("")
        raw.payload_path = path

        assert [i.code for i in rule_payload_must_not_be_empty(raw)] == ["W001_EMPTY_PAYLOAD"]
        assert rule_mos_ru_cells_structure(raw) == []
        assert rule_schema_columns_present(raw, ["ID"]) == []

    def test_broken_file_reports_e002(self, tmp_path: Path) -> None:
        path = tmp_path / "rows.json"
        path.write_text('[{"a": 1},', encoding="utf-8")
        raw = self.file_raw("")
        raw.payload_path = path

        assert [i.code for i in rule_payload_must_be_valid_json(raw)] == ["E002_INVALID_JSON"]
        assert rule_payload_must_not_be_empty(raw) == []

    def test_scan_is_cached_on_the_response(self, tmp_path: Path) -> None:
        path = tmp_path / "rows.json"
        path.write_text(rows_payload(ROWS_JSON), encoding="utf-8")
        raw = self.file_raw("")
        raw.payload_path = path

        rule_payload_must_be_valid_json(raw)
        path.unlink()  # the cached scan must survive the file disappearing
        assert rule_payload_must_be_valid_json(raw) == []

    def test_non_json_response_has_empty_scan(self) -> None:
        raw = make_raw("<html></html>", content_type="text/html")
        assert rule_payload_must_be_valid_json(raw) == []
        assert rule_payload_must_not_be_empty(raw) == []
