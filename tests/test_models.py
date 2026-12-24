"""Tests for the Pydantic contracts and owner normalization."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from mosdata_health.models import Dataset, HealthCheckResult, LintIssue, RawResponse
from mosdata_health.owners import OWNER_MAPPING, UNKNOWN_OWNER, normalize_owner


class TestLintIssueCode:
    @pytest.mark.parametrize(
        "code",
        [
            "E001_CONTENT_TYPE_MISMATCH",
            "E002_INVALID_JSON",
            "W001_EMPTY_PAYLOAD",
            "W002_CELLS_NOT_DICT",
            "W003_SCHEMA_COLUMN_MISSING",
            "I001_FLAT_ROWS_PATTERN",
            "I002_GLOBAL_ID_PRESENT",
        ],
    )
    def test_real_codes_are_valid(self, code: str) -> None:
        issue = LintIssue(code=code, severity="error", message="x")
        assert issue.code == code

    @pytest.mark.parametrize("code", ["BAD", "E1_OOPS", "X001_NOPE", "e001_lower", "E001"])
    def test_bad_codes_are_rejected(self, code: str) -> None:
        with pytest.raises(ValidationError):
            LintIssue(code=code, severity="error", message="x")


class TestHealthCheckResult:
    def _result(self, severities: list[str]) -> HealthCheckResult:
        dataset = Dataset(id="1", title="T")
        raw = RawResponse(
            dataset_id="1",
            http_status=200,
            content_type="application/json",
            content_length=2,
            response_time_ms=1.0,
            payload="[]",
            is_json_content_type=True,
        )
        issues = [
            LintIssue(code="E001_CONTENT_TYPE_MISMATCH", severity=s, message="x")  # type: ignore[arg-type]
            for s in severities
        ]
        return HealthCheckResult(dataset=dataset, raw=raw, issues=issues, is_healthy=True)

    def test_counts_by_severity(self) -> None:
        result = self._result(["error", "warning", "warning", "info"])
        assert result.error_count == 1
        assert result.warning_count == 2
        assert result.info_count == 1

    def test_checked_at_is_timezone_aware(self) -> None:
        result = self._result([])
        assert result.checked_at.tzinfo is not None
        assert result.checked_at.tzinfo == UTC

    def test_dataset_defaults(self) -> None:
        dataset = Dataset(id="1", title="T")
        assert dataset.owner == UNKNOWN_OWNER
        assert dataset.format == "json"
        assert dataset.columns == []
        assert dataset.updated_at is None

    def test_updated_at_accepts_naive_datetime(self) -> None:
        dataset = Dataset(id="1", title="T", updated_at=datetime(2026, 10, 23))
        assert dataset.updated_at is not None
        assert dataset.updated_at.year == 2026


class TestOwners:
    def test_known_department(self) -> None:
        name = "Департамент транспорта и развития дорожно-транспортной инфраструктуры города Москвы"
        assert normalize_owner(name) == "ДТИ"

    def test_unknown_returns_sentinel_not_first_word(self) -> None:
        # The old implementation returned "Департамент", collapsing every agency
        # into one leaderboard row. That must not happen again.
        assert normalize_owner("Департамент чего-то нового города Москвы") == UNKNOWN_OWNER

    @pytest.mark.parametrize("value", ["", "   "])
    def test_blank_input(self, value: str) -> None:
        assert normalize_owner(value) == UNKNOWN_OWNER

    def test_whitespace_is_stripped(self) -> None:
        name = "Департамент здравоохранения города Москвы"
        assert normalize_owner("  " + name + "  ") == "ДЗМ"

    def test_mapping_values_are_short(self) -> None:
        assert all(len(v) <= 20 for v in OWNER_MAPPING.values())
