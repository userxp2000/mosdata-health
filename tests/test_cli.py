"""Tests for the CLI entry point.

The pipeline inside ``_run_check`` is isolated by patching the two network-facing
functions; the CLI itself (argument parsing, error handling, report writing) is
then exercised through Typer's test runner.
"""

from __future__ import annotations

import logging
from pathlib import Path

import httpx
import pytest
from conftest import DATASET_ID, ROWS_JSON, make_raw, rows_payload
from typer.testing import CliRunner

from mosdata_health import cli, pipeline, storage
from mosdata_health.batch import BatchFailure, BatchOutcome
from mosdata_health.catalog import CatalogEntry
from mosdata_health.linter.runner import run_all_rules
from mosdata_health.models import Dataset, HealthCheckResult, LintIssue, RawResponse

runner = CliRunner()


def make_result(healthy: bool = True) -> HealthCheckResult:
    dataset = Dataset(
        id=DATASET_ID,
        title="Пассажиропоток по станциям Московского метрополитена",
        owner="ДТИ",
        owner_long="Департамент транспорта",
        ident_name="PTMMS",
        json_url="https://data-v2.mos.ru/api/v2/odata/export/catalog?idFile=40010611",
        version=1,
        release_num=36,
        row_count=6756,
        columns=["ID", "NameOfStation"],
    )
    raw = make_raw(rows_payload(ROWS_JSON))
    issues = run_all_rules(raw, dataset)
    if not healthy:
        issues = [*issues, *run_all_rules(make_raw("<html/>", content_type="text/html"))]
    return HealthCheckResult(dataset=dataset, raw=raw, issues=issues, is_healthy=healthy)


class TestCheckCommand:
    def test_healthy_run_writes_report(self, tmp_path: Path, monkeypatch) -> None:
        async def fake_run(dataset_id: str) -> HealthCheckResult:
            return make_result(healthy=True)

        monkeypatch.setattr(cli, "_run_check", fake_run)
        output = tmp_path / "report.md"

        result = runner.invoke(cli.app, ["check", DATASET_ID, "--output", str(output)])

        assert result.exit_code == 0
        assert output.exists()
        assert "HEALTHY" in output.read_text(encoding="utf-8")

    def test_unhealthy_run_reports_error_count(self, tmp_path: Path, monkeypatch) -> None:
        async def fake_run(dataset_id: str) -> HealthCheckResult:
            return make_result(healthy=False)

        monkeypatch.setattr(cli, "_run_check", fake_run)
        output = tmp_path / "report.md"

        result = runner.invoke(cli.app, ["check", DATASET_ID, "--output", str(output)])

        assert result.exit_code == 0
        assert "UNHEALTHY" in result.stdout

    def test_runtime_error_exits_with_code_1(self, tmp_path: Path, monkeypatch) -> None:
        async def fake_run(dataset_id: str) -> HealthCheckResult:
            raise RuntimeError("catalog is down")

        monkeypatch.setattr(cli, "_run_check", fake_run)
        output = tmp_path / "report.md"

        result = runner.invoke(cli.app, ["check", DATASET_ID, "--output", str(output)])

        assert result.exit_code == 1
        assert "catalog is down" in result.stdout
        assert not output.exists()

    def test_http_error_exits_with_code_1(self, tmp_path: Path, monkeypatch) -> None:
        async def fake_run(dataset_id: str) -> HealthCheckResult:
            raise httpx.ConnectError("no route")

        monkeypatch.setattr(cli, "_run_check", fake_run)
        output = tmp_path / "report.md"

        result = runner.invoke(cli.app, ["check", DATASET_ID, "--output", str(output)])

        assert result.exit_code == 1
        assert not output.exists()


class TestRunCheck:
    async def test_full_pipeline_with_patched_io(self, monkeypatch) -> None:
        dataset = Dataset(
            id=DATASET_ID,
            title="Пассажиропоток",
            owner="ДТИ",
            owner_long="Департамент транспорта",
            json_url="https://data-v2.mos.ru/catalog?idFile=1",
            version=1,
            release_num=36,
            row_count=6756,
            columns=["ID", "NameOfStation"],
        )
        raw = make_raw(rows_payload(ROWS_JSON))

        async def fake_metadata(client: httpx.AsyncClient, dataset_id: str) -> Dataset:
            return dataset

        async def fake_data(client: httpx.AsyncClient, ds: Dataset) -> RawResponse:
            return raw

        monkeypatch.setattr(pipeline, "fetch_dataset_metadata", fake_metadata)
        monkeypatch.setattr(pipeline, "fetch_dataset_data", fake_data)

        result = await cli._run_check(DATASET_ID)

        assert result.dataset.id == DATASET_ID
        assert result.is_healthy is True
        assert result.issues

    async def test_missing_release_url_raises(self, monkeypatch) -> None:
        dataset = Dataset(id=DATASET_ID, title="T", json_url="")

        async def fake_metadata(client: httpx.AsyncClient, dataset_id: str) -> Dataset:
            return dataset

        monkeypatch.setattr(pipeline, "fetch_dataset_metadata", fake_metadata)

        with pytest.raises(RuntimeError, match="no published release file"):
            await cli._run_check(DATASET_ID)


class TestBatchCommand:
    def test_writes_report_per_dataset(self, tmp_path: Path, monkeypatch) -> None:
        async def fake_batch(**kwargs) -> BatchOutcome:
            outcome = BatchOutcome()
            outcome.results = [make_result()]
            outcome.failures = [BatchFailure(dataset_id="404", error="not found")]
            return outcome

        monkeypatch.setattr(cli, "_run_batch", fake_batch)
        out_dir = tmp_path / "reports"

        result = runner.invoke(cli.app, ["batch", "--limit", "1", "--output-dir", str(out_dir)])

        assert result.exit_code == 0
        assert "Checked 2 datasets" in result.stdout
        assert "1 healthy" in result.stdout
        assert (out_dir / f"{DATASET_ID}.md").exists()
        assert "not found" in result.stdout

    def test_network_error_exits_with_code_1(self, monkeypatch) -> None:
        async def fake_batch(**kwargs) -> BatchOutcome:
            raise httpx.ConnectError("no route")

        monkeypatch.setattr(cli, "_run_batch", fake_batch)
        result = runner.invoke(cli.app, ["batch"])
        assert result.exit_code == 1

    async def test_run_batch_defaults_to_downloads_order(self, monkeypatch) -> None:
        entries = [CatalogEntry(id=str(i), title=f"T{i}") for i in range(5)]
        seen: dict[str, object] = {}

        async def fake_catalog(client: httpx.AsyncClient) -> list[CatalogEntry]:
            return entries

        async def fake_counts(client, ids, **kwargs):
            seen["counted_ids"] = ids
            # Make dataset "4" the most popular, "0" the least.
            return {i: int(i) * 10 for i in ids} | {"0": 0}

        async def fake_run(client, ids, **kwargs):
            seen["ids"] = ids
            outcome = BatchOutcome()
            outcome.results = [make_result() for _ in ids]
            return outcome

        monkeypatch.setattr(cli, "fetch_catalog", fake_catalog)
        monkeypatch.setattr(cli, "fetch_download_counts", fake_counts)
        monkeypatch.setattr(cli, "run_batch", fake_run)

        outcome = await cli._run_batch(
            limit=2, offset=0, order=cli.BatchOrder.downloads, concurrency=3
        )

        assert seen["counted_ids"] == ["0", "1", "2", "3", "4"]
        # Ranked by downloads: 4, 3, 2, 1, 0 -> top 2 are "4" and "3".
        assert seen["ids"] == ["4", "3"]
        assert len(outcome.results) == 2

    async def test_run_batch_catalog_order_keeps_catalog_sequence(self, monkeypatch) -> None:
        entries = [CatalogEntry(id=str(i), title=f"T{i}") for i in range(5)]
        seen: dict[str, object] = {}

        async def fake_catalog(client: httpx.AsyncClient) -> list[CatalogEntry]:
            return entries

        async def fail_counts(*args, **kwargs):
            raise AssertionError("popularity lookup must be skipped for --order catalog")

        async def fake_run(client, ids, **kwargs):
            seen["ids"] = ids
            outcome = BatchOutcome()
            outcome.results = [make_result() for _ in ids]
            return outcome

        monkeypatch.setattr(cli, "fetch_catalog", fake_catalog)
        monkeypatch.setattr(cli, "fetch_download_counts", fail_counts)
        monkeypatch.setattr(cli, "run_batch", fake_run)

        await cli._run_batch(limit=2, offset=1, order=cli.BatchOrder.catalog, concurrency=3)

        assert seen["ids"] == ["1", "2"]


class TestHistoryRecording:
    def test_first_check_records_history(self, tmp_path: Path, monkeypatch) -> None:
        async def fake_run(dataset_id: str) -> HealthCheckResult:
            return make_result(healthy=True)

        monkeypatch.setattr(cli, "_run_check", fake_run)
        db = tmp_path / "history.db"

        result = runner.invoke(cli.app, ["check", DATASET_ID, "--db", str(db)])

        assert result.exit_code == 0
        assert "First recorded check" in result.stdout
        assert db.exists()

    def test_repeat_check_prints_diff(self, tmp_path: Path, monkeypatch) -> None:
        async def fake_run(dataset_id: str) -> HealthCheckResult:
            return make_result(healthy=True)

        monkeypatch.setattr(cli, "_run_check", fake_run)
        db = tmp_path / "history.db"

        runner.invoke(cli.app, ["check", DATASET_ID, "--db", str(db)])
        result = runner.invoke(cli.app, ["check", DATASET_ID, "--db", str(db)])

        assert result.exit_code == 0
        assert "Changes vs previous check" in result.stdout
        assert "no changes" in result.stdout


class TestBatchDbOption:
    def test_batch_saves_to_db(self, tmp_path: Path, monkeypatch) -> None:
        async def fake_batch(**kwargs) -> BatchOutcome:
            outcome = BatchOutcome()
            outcome.results = [make_result()]
            return outcome

        monkeypatch.setattr(cli, "_run_batch", fake_batch)
        db = tmp_path / "history.db"

        result = runner.invoke(
            cli.app, ["batch", "--output-dir", str(tmp_path / "reports"), "--db", str(db)]
        )

        assert result.exit_code == 0
        assert db.exists()


class TestHistoryCommand:
    def test_history_without_records(self, tmp_path: Path) -> None:
        db = tmp_path / "history.db"
        result = runner.invoke(cli.app, ["history", DATASET_ID, "--db", str(db)])
        assert result.exit_code == 0
        assert "No checks recorded" in result.stdout

    def test_history_renders_table(self, tmp_path: Path) -> None:
        db = tmp_path / "history.db"
        conn = storage.connect(db)
        try:
            storage.save_result(conn, make_result())
        finally:
            conn.close()

        result = runner.invoke(cli.app, ["history", DATASET_ID, "--db", str(db)])

        assert result.exit_code == 0
        assert "History for dataset" in result.stdout
        assert "healthy" in result.stdout


class TestDiffFormatting:
    def test_no_changes(self) -> None:
        diff = storage.CheckDiff(previous_healthy=True, current_healthy=True)
        assert "no changes" in cli._format_diff(diff)

    def test_new_and_resolved_issues(self) -> None:
        diff = storage.CheckDiff(
            previous_healthy=True,
            current_healthy=False,
            new_issues=[
                LintIssue(code="E001_CONTENT_TYPE_MISMATCH", severity="error", message="x")
            ],
            resolved_issues=[LintIssue(code="W001_EMPTY_PAYLOAD", severity="warning", message="y")],
            error_delta=1,
        )
        text = cli._format_diff(diff)
        assert "E001_CONTENT_TYPE_MISMATCH" in text
        assert "W001_EMPTY_PAYLOAD" in text
        assert "errors +1" in text


class TestLeaderboardCommand:
    def test_leaderboard_without_records(self, tmp_path: Path) -> None:
        db = tmp_path / "history.db"
        result = runner.invoke(cli.app, ["leaderboard", "--db", str(db)])
        assert result.exit_code == 0
        assert "No checks recorded" in result.stdout

    def test_leaderboard_renders_and_saves(self, tmp_path: Path) -> None:
        db = tmp_path / "history.db"
        conn = storage.connect(db)
        try:
            storage.save_result(conn, make_result())
        finally:
            conn.close()
        out = tmp_path / "board.md"

        result = runner.invoke(cli.app, ["leaderboard", "--db", str(db), "--output", str(out)])

        assert result.exit_code == 0
        assert "Owner Leaderboard" in result.stdout
        assert "Owner Leaderboard" in out.read_text(encoding="utf-8")

    def test_leaderboard_without_output_file(self, tmp_path: Path) -> None:
        db = tmp_path / "history.db"
        conn = storage.connect(db)
        try:
            storage.save_result(conn, make_result())
        finally:
            conn.close()

        result = runner.invoke(cli.app, ["leaderboard", "--db", str(db)])

        assert result.exit_code == 0
        assert "Owner Leaderboard" in result.stdout

    def test_check_html_format(self, tmp_path: Path, monkeypatch) -> None:
        async def fake_run(dataset_id: str) -> HealthCheckResult:
            return make_result(healthy=True)

        monkeypatch.setattr(cli, "_run_check", fake_run)
        out = tmp_path / "report.html"

        result = runner.invoke(
            cli.app, ["check", DATASET_ID, "--output", str(out), "--format", "html"]
        )

        assert result.exit_code == 0
        text = out.read_text(encoding="utf-8")
        assert "<html" in text.lower()


class TestCallback:
    def test_help_lists_check_command(self) -> None:
        result = runner.invoke(cli.app, ["--help"])
        assert result.exit_code == 0
        assert "check" in result.stdout
        assert "batch" in result.stdout
        assert "history" in result.stdout
        assert "leaderboard" in result.stdout

    def test_verbose_flag_sets_debug_logging(self, tmp_path: Path) -> None:
        result = runner.invoke(
            cli.app, ["--verbose", "history", DATASET_ID, "--db", str(tmp_path / "h.db")]
        )
        assert result.exit_code == 0
        assert logging.getLogger().level == logging.DEBUG

    def test_owners_warning_is_debug_only(self, caplog) -> None:
        from mosdata_health.owners import normalize_owner

        with caplog.at_level(logging.DEBUG, logger="mosdata_health.owners"):
            normalize_owner("Совсем новое ведомство города Москвы")
        assert "OWNER_MAPPING" in caplog.text

        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="mosdata_health.owners"):
            normalize_owner("Совсем новое ведомство города Москвы")
        assert caplog.text == ""
