"""Tests for the CLI entry point.

The pipeline inside ``_run_check`` is isolated by patching the two network-facing
functions; the CLI itself (argument parsing, error handling, report writing) is
then exercised through Typer's test runner.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from conftest import DATASET_ID, ROWS_JSON, make_raw, rows_payload
from typer.testing import CliRunner

from mosdata_health import cli
from mosdata_health.linter.runner import run_all_rules
from mosdata_health.models import Dataset, HealthCheckResult, RawResponse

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

        monkeypatch.setattr(cli, "fetch_dataset_metadata", fake_metadata)
        monkeypatch.setattr(cli, "fetch_dataset_data", fake_data)

        result = await cli._run_check(DATASET_ID)

        assert result.dataset.id == DATASET_ID
        assert result.is_healthy is True
        assert result.issues

    async def test_missing_release_url_raises(self, monkeypatch) -> None:
        dataset = Dataset(id=DATASET_ID, title="T", json_url="")

        async def fake_metadata(client: httpx.AsyncClient, dataset_id: str) -> Dataset:
            return dataset

        monkeypatch.setattr(cli, "fetch_dataset_metadata", fake_metadata)

        with pytest.raises(RuntimeError, match="no published release file"):
            await cli._run_check(DATASET_ID)


class TestCallback:
    def test_help_lists_check_command(self) -> None:
        result = runner.invoke(cli.app, ["--help"])
        assert result.exit_code == 0
        assert "check" in result.stdout
