"""Tests pinned to the real data.mos.ru responses for dataset 62743.

The fixtures in ``tests/fixtures/`` are snapshots of live API answers, sanitized
of personal data. These tests document the actual portal behaviour and fail if
the shape changes in a way the parser does not handle.
"""

from __future__ import annotations

import json

from conftest import (
    DATASET_JSON,
    DECLARED_COLUMNS,
    FIXTURES,
    MANIFEST_JSON,
    ROWS_JSON,
    make_raw,
)

from mosdata_health.linter.rules import rule_schema_columns_present
from mosdata_health.linter.runner import run_all_rules
from mosdata_health.models import MosApiResponse

PII_MARKERS = ("respPerson", "Yatskova", "Яцкова", "Елена", "Валерьевна", "@transport.mos.ru")


class TestFixturesAreClean:
    def test_no_personal_data_leaked(self) -> None:
        blob = "\n".join(p.read_text(encoding="utf-8") for p in FIXTURES.glob("*.json"))
        for marker in PII_MARKERS:
            assert marker not in blob, f"personal data leaked into fixtures: {marker}"

    def test_all_fixtures_are_valid_json(self) -> None:
        for path in FIXTURES.glob("*.json"):
            json.loads(path.read_text(encoding="utf-8"))

    def test_expected_files_present(self) -> None:
        names = {p.name for p in FIXTURES.glob("*.json")}
        assert names == {"62743_dataset.json", "62743_manifest.json", "62743_rows.json"}


class TestRealDatasetMetadata:
    def test_parses_without_errors(self) -> None:
        parsed = MosApiResponse.model_validate(DATASET_JSON)
        assert parsed.generalInfo.identNumber.identName == "PTMMS"
        assert parsed.actualData.versionNum == 1
        assert parsed.actualData.releaseNum == 36

    def test_declares_eight_columns(self) -> None:
        assert len(DECLARED_COLUMNS) == 8
        assert "ID" in DECLARED_COLUMNS

    def test_owner_is_long_department_name(self) -> None:
        assert DATASET_JSON["generalInfo"]["oiv"]["name"].startswith("Департамент транспорта")

    def test_release_block_matches_actual_data(self) -> None:
        release = DATASET_JSON["release"]
        assert release["releaseNum"] == DATASET_JSON["actualData"]["releaseNum"]
        assert release["cntObjects"] == 6756

    def test_dates_are_not_iso(self) -> None:
        # Documented quirk: dates come as DD.MM.YYYY HH:MM:SS.
        assert "." in DATASET_JSON["release"]["createDate"]
        assert "T" not in DATASET_JSON["release"]["createDate"]


class TestRealManifest:
    def test_points_to_data_v2_host(self) -> None:
        source = MANIFEST_JSON["data"][0]["source"]
        assert source.startswith("https://data-v2.mos.ru/")

    def test_identifier_matches_inn_and_ident_name(self) -> None:
        assert MANIFEST_JSON["identifier"] == "7704786030-PTMMS"

    def test_publisher_block_is_empty_after_sanitizing(self) -> None:
        assert MANIFEST_JSON.get("publisher") == {}


class TestRealRows:
    def test_rows_are_flat_objects(self) -> None:
        assert ROWS_JSON
        assert all(isinstance(row, dict) for row in ROWS_JSON)
        assert "Cells" not in ROWS_JSON[0]

    def test_column_layout_matches_structure_minus_id(self) -> None:
        actual = set(ROWS_JSON[0].keys())
        assert actual == set(DECLARED_COLUMNS) - {"ID"}

    def test_id_is_absent_from_every_row(self) -> None:
        # The finding this tool exists for: ID is declared but never delivered.
        assert all("ID" not in row for row in ROWS_JSON)


class TestRealDataEndToEnd:
    def test_schema_rule_fires_on_real_rows(self, dataset) -> None:
        raw = make_raw(json.dumps(ROWS_JSON, ensure_ascii=False))
        codes = [i.code for i in rule_schema_columns_present(raw, dataset.columns)]
        assert codes == ["W003_SCHEMA_COLUMN_MISSING"]

    def test_full_rule_set_on_real_rows(self, dataset) -> None:
        raw = make_raw(json.dumps(ROWS_JSON, ensure_ascii=False))
        issues = run_all_rules(raw, dataset)
        codes = {i.code for i in issues}

        assert "W003_SCHEMA_COLUMN_MISSING" in codes
        assert "I001_FLAT_ROWS_PATTERN" in codes
        assert "I002_GLOBAL_ID_PRESENT" in codes
        assert not any(i.severity == "error" for i in issues)
