"""Tests for the SQLite history and before/after comparison."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from conftest import ROWS_JSON, make_raw, rows_payload

from mosdata_health.linter.runner import run_all_rules
from mosdata_health.models import Dataset, HealthCheckResult, LintIssue
from mosdata_health.storage import (
    StoredCheck,
    compare_checks,
    connect,
    latest_check,
    latest_checks,
    load_history,
    previous_check,
    save_result,
    to_stored,
)


def make_result(
    dataset_id: str = "62743",
    *,
    issues: list[LintIssue] | None = None,
    healthy: bool = True,
    owner: str = "ДТИ",
) -> HealthCheckResult:
    dataset = Dataset(id=dataset_id, title=f"Dataset {dataset_id}", owner=owner)
    raw = make_raw(rows_payload(ROWS_JSON))
    if issues is None:
        issues = run_all_rules(raw, dataset)
    return HealthCheckResult(
        dataset=dataset,
        raw=raw,
        issues=issues,
        is_healthy=healthy,
        checked_at=datetime(2026, 12, 24, 12, 0, tzinfo=UTC),
    )


def issue(code: str, message: str = "msg", path: str | None = None) -> LintIssue:
    return LintIssue(code=code, severity="warning", message=message, json_path=path)


class TestPersistence:
    def test_save_and_latest(self, tmp_path: Path) -> None:
        conn = connect(tmp_path / "history.db")
        try:
            row_id = save_result(conn, make_result())
            stored = latest_check(conn, "62743")
        finally:
            conn.close()

        assert row_id > 0
        assert stored is not None
        assert stored.id == row_id
        assert stored.dataset_id == "62743"
        assert stored.title == "Dataset 62743"
        assert stored.owner == "ДТИ"
        assert stored.is_healthy is True
        assert stored.checked_at == datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
        assert [i.code for i in stored.issues] == [i.code for i in make_result().issues]
        assert stored.http_status == 200
        assert stored.body_bytes > 0

    def test_latest_returns_none_when_empty(self, tmp_path: Path) -> None:
        conn = connect(tmp_path / "history.db")
        try:
            assert latest_check(conn, "62743") is None
            assert load_history(conn, "62743") == []
            assert latest_checks(conn) == []
        finally:
            conn.close()

    def test_previous_and_history_order(self, tmp_path: Path) -> None:
        conn = connect(tmp_path / "history.db")
        try:
            first = save_result(conn, make_result())
            second = save_result(conn, make_result())
            save_result(conn, make_result("999"))

            history = load_history(conn, "62743")
            limited = load_history(conn, "62743", limit=1)
            previous = previous_check(conn, "62743", second)
            before_first = previous_check(conn, "62743", first)
        finally:
            conn.close()

        assert [c.id for c in history] == [second, first]
        assert [c.id for c in limited] == [second]
        assert previous is not None
        assert previous.id == first
        assert before_first is None

    def test_latest_checks_picks_newest_per_dataset(self, tmp_path: Path) -> None:
        conn = connect(tmp_path / "history.db")
        try:
            save_result(conn, make_result("1"))
            newest_1 = save_result(conn, make_result("1"))
            newest_2 = save_result(conn, make_result("2"))
            latest = latest_checks(conn)
        finally:
            conn.close()

        assert [(c.dataset_id, c.id) for c in latest] == [("1", newest_1), ("2", newest_2)]

    def test_to_stored_matches_result(self) -> None:
        result = make_result()
        stored = to_stored(result)
        assert isinstance(stored, StoredCheck)
        assert stored.id is None
        assert stored.dataset_id == "62743"
        assert stored.error_count == result.error_count
        assert stored.warning_count == result.warning_count
        assert stored.info_count == result.info_count


class TestCompare:
    def test_identical_checks_have_no_changes(self) -> None:
        stored = to_stored(make_result())
        diff = compare_checks(stored, stored)
        assert diff.has_changes is False
        assert diff.status_changed is False
        assert diff.new_issues == []
        assert diff.resolved_issues == []

    def test_new_and_resolved_issues(self) -> None:
        previous = StoredCheck(
            dataset_id="1",
            checked_at=datetime.now(UTC),
            is_healthy=True,
            error_count=0,
            warning_count=1,
            info_count=0,
            issues=[
                issue("W001_EMPTY_PAYLOAD", "old"),
                issue("W003_SCHEMA_COLUMN_MISSING", "same"),
            ],
        )
        current = StoredCheck(
            dataset_id="1",
            checked_at=datetime.now(UTC),
            is_healthy=False,
            error_count=1,
            warning_count=1,
            info_count=0,
            issues=[
                issue("W003_SCHEMA_COLUMN_MISSING", "same"),
                issue("E001_CONTENT_TYPE_MISMATCH", "new", "[0]"),
            ],
        )

        diff = compare_checks(previous, current)

        assert diff.status_changed is True
        assert [i.code for i in diff.new_issues] == ["E001_CONTENT_TYPE_MISMATCH"]
        assert [i.code for i in diff.resolved_issues] == ["W001_EMPTY_PAYLOAD"]
        assert diff.error_delta == 1
        assert diff.warning_delta == 0
        assert diff.info_delta == 0
        assert diff.has_changes is True

    def test_duplicate_issues_are_matched_one_to_one(self) -> None:
        previous = StoredCheck(
            dataset_id="1",
            checked_at=datetime.now(UTC),
            is_healthy=True,
            issues=[issue("W001_EMPTY_PAYLOAD", "dup")],
        )
        current = StoredCheck(
            dataset_id="1",
            checked_at=datetime.now(UTC),
            is_healthy=True,
            issues=[issue("W001_EMPTY_PAYLOAD", "dup"), issue("W001_EMPTY_PAYLOAD", "dup")],
        )

        diff = compare_checks(previous, current)

        assert [i.code for i in diff.new_issues] == ["W001_EMPTY_PAYLOAD"]
        assert diff.resolved_issues == []
