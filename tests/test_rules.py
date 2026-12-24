"""Tests for the lint rules and the runner."""

from __future__ import annotations

import json

from conftest import CELLS_ROWS_JSON, ROWS_JSON, make_raw, rows_payload

from mosdata_health.linter.rules import (
    rule_content_type_must_be_json,
    rule_mos_ru_cells_structure,
    rule_payload_must_be_valid_json,
    rule_payload_must_not_be_empty,
    rule_schema_columns_present,
)
from mosdata_health.linter.runner import run_all_rules
from mosdata_health.models import Dataset


def codes(issues: list) -> list[str]:
    return [i.code for i in issues]


class TestContentType:
    def test_html_is_an_error(self) -> None:
        raw = make_raw("<html></html>", content_type="text/html")
        assert codes(rule_content_type_must_be_json(raw)) == ["E001_CONTENT_TYPE_MISMATCH"]

    def test_json_passes(self) -> None:
        raw = make_raw("[]")
        assert rule_content_type_must_be_json(raw) == []


class TestValidJson:
    def test_broken_json_is_an_error(self) -> None:
        raw = make_raw('{"cells": [')
        issues = rule_payload_must_be_valid_json(raw)
        assert codes(issues) == ["E002_INVALID_JSON"]
        assert "line" in issues[0].message.lower()

    def test_non_json_content_type_is_skipped(self) -> None:
        # Already reported by E001, so this rule must stay silent.
        raw = make_raw("<html></html>", content_type="text/html")
        assert rule_payload_must_be_valid_json(raw) == []


class TestEmptyPayload:
    def test_empty_array_is_a_warning(self) -> None:
        raw = make_raw("[]")
        assert codes(rule_payload_must_not_be_empty(raw)) == ["W001_EMPTY_PAYLOAD"]

    def test_empty_object_is_a_warning(self) -> None:
        raw = make_raw("{}")
        assert codes(rule_payload_must_not_be_empty(raw)) == ["W001_EMPTY_PAYLOAD"]

    def test_null_is_a_warning(self) -> None:
        raw = make_raw("null")
        assert codes(rule_payload_must_not_be_empty(raw)) == ["W001_EMPTY_PAYLOAD"]

    def test_non_empty_payload_passes(self) -> None:
        raw = make_raw(rows_payload(ROWS_JSON))
        assert rule_payload_must_not_be_empty(raw) == []

    def test_broken_json_is_skipped(self) -> None:
        raw = make_raw("{oops")
        assert rule_payload_must_not_be_empty(raw) == []


class TestStructure:
    def test_flat_rows_are_reported_as_info(self) -> None:
        raw = make_raw(rows_payload(ROWS_JSON))
        issues = rule_mos_ru_cells_structure(raw)
        assert "I001_FLAT_ROWS_PATTERN" in codes(issues)
        assert "I002_GLOBAL_ID_PRESENT" in codes(issues)
        assert all(i.severity == "info" for i in issues)

    def test_cells_pattern_is_reported_as_info(self) -> None:
        raw = make_raw(rows_payload(CELLS_ROWS_JSON))
        issues = rule_mos_ru_cells_structure(raw)
        assert codes(issues) == ["I001_MOS_RU_CELLS_PATTERN"]
        assert issues[0].json_path == "[0].Cells"

    def test_cells_not_a_dict_is_a_warning(self) -> None:
        raw = make_raw(json.dumps([{"id": 1, "Cells": "oops"}]))
        issues = rule_mos_ru_cells_structure(raw)
        assert codes(issues) == ["W002_CELLS_NOT_DICT"]

    def test_empty_and_broken_payloads_are_skipped(self) -> None:
        assert rule_mos_ru_cells_structure(make_raw("[]")) == []
        assert rule_mos_ru_cells_structure(make_raw("{oops")) == []

    def test_non_list_payload_is_skipped(self) -> None:
        assert rule_mos_ru_cells_structure(make_raw('{"a": 1}')) == []

    def test_rows_of_non_objects_are_skipped(self) -> None:
        assert rule_mos_ru_cells_structure(make_raw("[1, 2, 3]")) == []

    def test_flat_rows_without_global_id(self) -> None:
        raw = make_raw(json.dumps([{"NameOfStation": "Митино", "Year": 2021}]))
        issues = rule_mos_ru_cells_structure(raw)
        assert codes(issues) == ["I001_FLAT_ROWS_PATTERN"]


class TestSchemaColumns:
    def test_missing_column_is_a_warning(self) -> None:
        raw = make_raw(rows_payload(ROWS_JSON))
        issues = rule_schema_columns_present(raw, ["ID", "NameOfStation"])
        assert codes(issues) == ["W003_SCHEMA_COLUMN_MISSING"]
        assert "ID" in issues[0].message

    def test_all_columns_present(self) -> None:
        raw = make_raw(rows_payload(ROWS_JSON))
        assert rule_schema_columns_present(raw, ["NameOfStation", "Year"]) == []

    def test_no_declared_columns(self) -> None:
        raw = make_raw(rows_payload(ROWS_JSON))
        assert rule_schema_columns_present(raw, []) == []

    def test_cells_shape_is_understood(self) -> None:
        raw = make_raw(rows_payload(CELLS_ROWS_JSON))
        assert rule_schema_columns_present(raw, ["Station"]) == []
        assert codes(rule_schema_columns_present(raw, ["Missing"])) == [
            "W003_SCHEMA_COLUMN_MISSING"
        ]

    def test_broken_or_empty_payload_is_skipped(self) -> None:
        assert rule_schema_columns_present(make_raw("{oops"), ["ID"]) == []
        assert rule_schema_columns_present(make_raw("[]"), ["ID"]) == []

    def test_non_object_rows_are_skipped(self) -> None:
        raw = make_raw(json.dumps([{"NameOfStation": "Митино"}, "garbage", 42]))
        assert rule_schema_columns_present(raw, ["NameOfStation"]) == []
        assert codes(rule_schema_columns_present(raw, ["ID"])) == ["W003_SCHEMA_COLUMN_MISSING"]


class TestRunner:
    def test_healthy_dataset_without_metadata(self) -> None:
        raw = make_raw(rows_payload(ROWS_JSON))
        issues = run_all_rules(raw)
        assert "E001_CONTENT_TYPE_MISMATCH" not in codes(issues)
        assert "W003_SCHEMA_COLUMN_MISSING" not in codes(issues)

    def test_runner_checks_schema_when_dataset_given(self, dataset: Dataset) -> None:
        raw = make_raw(rows_payload(ROWS_JSON))
        issues = run_all_rules(raw, dataset)
        assert "W003_SCHEMA_COLUMN_MISSING" in codes(issues)

    def test_html_payload_produces_only_content_type_error(self) -> None:
        raw = make_raw("<html>500</html>", content_type="text/html")
        assert codes(run_all_rules(raw)) == ["E001_CONTENT_TYPE_MISMATCH"]
