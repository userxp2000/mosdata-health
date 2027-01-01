"""CLI entry point for mosdata-health.

Usage::

    mosdata-health check 62743
    mosdata-health check 62743 --output report.md
    mosdata-health batch --limit 20 --concurrency 4 --output-dir reports
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import httpx
import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from mosdata_health import pipeline, storage
from mosdata_health.batch import BatchOutcome, make_client, run_batch
from mosdata_health.catalog import fetch_catalog
from mosdata_health.config import (
    BATCH_CONCURRENCY,
    DEFAULT_DB_PATH,
    DEMO_DATASET_ID,
    DOWNLOAD_TIMEOUT_S,
    POPULARITY_CONCURRENCY,
    POPULARITY_RATE_INTERVAL_S,
)
from mosdata_health.leaderboard import build_leaderboard, render_leaderboard_markdown
from mosdata_health.models import CatalogEntry, HealthCheckResult
from mosdata_health.popularity import fetch_download_counts, select_top_by_downloads
from mosdata_health.reporter import generate_markdown_report
from mosdata_health.reporter_html import generate_html_report

logger = logging.getLogger(__name__)

app = typer.Typer(help="Health checker for data.mos.ru open datasets")
console = Console()


class ReportFormat(StrEnum):
    """Supported report formats for ``check``."""

    markdown = "md"
    html = "html"


class BatchOrder(StrEnum):
    """How ``batch`` picks datasets out of the catalog."""

    downloads = "downloads"
    catalog = "catalog"


@app.callback()
def main(
    verbose: Annotated[
        bool,
        typer.Option(
            "--verbose",
            "-v",
            help="Enhanced logging: DEBUG level, per-request HTTP logs, unmapped owners",
        ),
    ] = False,
) -> None:
    """Health checker for data.mos.ru open datasets."""
    logging.basicConfig(
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        force=True,
    )
    logging.getLogger().setLevel(logging.DEBUG if verbose else logging.WARNING)


@app.command()
def check(
    dataset_id: Annotated[
        str, typer.Argument(help="Dataset ID from data.mos.ru (e.g. 62743)")
    ] = DEMO_DATASET_ID,
    output: Annotated[str, typer.Option(help="Output markdown file")] = "report.md",
    fmt: Annotated[
        ReportFormat, typer.Option("--format", help="Report format: md or html")
    ] = ReportFormat.markdown,
    db: Annotated[
        str | None,
        typer.Option(help="SQLite history database; saves the check and prints the diff"),
    ] = None,
) -> None:
    """Run a health check on a single dataset and produce a Markdown report."""
    console.print(Panel(f"[bold]Checking dataset {dataset_id}...[/bold]", expand=False))
    try:
        result = asyncio.run(_run_check(dataset_id))
    except (httpx.HTTPError, RuntimeError, ValueError) as e:
        console.print(f"[bold red]✗ Error:[/bold red] {e}")
        raise typer.Exit(1) from e

    report = (
        generate_html_report(result)
        if fmt == ReportFormat.html
        else generate_markdown_report(result)
    )
    Path(output).write_text(report, encoding="utf-8")
    console.print(f"[green]✓[/green] Report saved to {output}")

    if db:
        _record_check(db, result)

    if result.is_healthy:
        console.print(Panel("[bold green]✅ DATASET IS HEALTHY[/bold green]", expand=False))
    else:
        console.print(
            Panel(
                f"[bold red]❌ DATASET IS UNHEALTHY ({result.error_count} errors)[/bold red]",
                expand=False,
            )
        )


@app.command()
def batch(
    limit: Annotated[int, typer.Option(help="How many datasets to check")] = 10,
    offset: Annotated[int, typer.Option(help="Skip this many ranked entries")] = 0,
    order: Annotated[
        BatchOrder,
        typer.Option(
            "--order",
            help="downloads: most downloaded first (default); catalog: catalog order",
        ),
    ] = BatchOrder.downloads,
    concurrency: Annotated[
        int, typer.Option(help="Datasets checked at the same time")
    ] = BATCH_CONCURRENCY,
    output_dir: Annotated[str, typer.Option(help="Directory for per-dataset reports")] = "reports",
    db: Annotated[str | None, typer.Option(help="SQLite history database to save results")] = None,
) -> None:
    """Check the most popular datasets and write one Markdown report per dataset."""
    try:
        outcome = asyncio.run(
            _run_batch(limit=limit, offset=offset, order=order, concurrency=concurrency)
        )
    except (httpx.HTTPError, RuntimeError, ValueError) as e:
        console.print(f"[bold red]✗ Error:[/bold red] {e}")
        raise typer.Exit(1) from e

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    conn = storage.connect(db) if db else None
    try:
        for result in outcome.results:
            report = generate_markdown_report(result)
            (out_dir / f"{result.dataset.id}.md").write_text(report, encoding="utf-8")
            if conn is not None:
                storage.save_result(conn, result)
    finally:
        if conn is not None:
            conn.close()

    console.print(
        f"Checked {outcome.total} datasets: {outcome.healthy_count} healthy, "
        f"{outcome.unhealthy_count} unhealthy, {len(outcome.failures)} failed"
    )
    for failure in outcome.failures:
        console.print(f"[red]✗[/red] {failure.dataset_id}: {failure.error}")


@app.command()
def history(
    dataset_id: Annotated[str, typer.Argument(help="Dataset ID to inspect")] = DEMO_DATASET_ID,
    db: Annotated[str, typer.Option(help="SQLite history database")] = DEFAULT_DB_PATH,
    limit: Annotated[int, typer.Option(help="How many checks to show")] = 10,
) -> None:
    """Show the recorded check history of a dataset."""
    conn = storage.connect(db)
    try:
        checks = storage.load_history(conn, dataset_id, limit=limit)
    finally:
        conn.close()

    if not checks:
        console.print(f"[yellow]No checks recorded for dataset {dataset_id} in {db}.[/yellow]")
        return

    table = Table(title=f"History for dataset {dataset_id}")
    table.add_column("Checked at")
    table.add_column("Status")
    table.add_column("E", justify="right")
    table.add_column("W", justify="right")
    table.add_column("I", justify="right")
    table.add_column("HTTP", justify="right")
    table.add_column("ms", justify="right")
    for item in checks:
        table.add_row(
            item.checked_at.strftime("%Y-%m-%d %H:%M"),
            "healthy" if item.is_healthy else "unhealthy",
            str(item.error_count),
            str(item.warning_count),
            str(item.info_count),
            str(item.http_status),
            f"{item.response_time_ms:.0f}",
        )
    console.print(table)


@app.command()
def leaderboard(
    db: Annotated[str, typer.Option(help="SQLite history database")] = DEFAULT_DB_PATH,
    limit: Annotated[int, typer.Option(help="How many owners to show")] = 15,
    output: Annotated[str | None, typer.Option(help="Write Markdown leaderboard to a file")] = None,
) -> None:
    """Rank dataset owners by health rate across all recorded checks."""
    conn = storage.connect(db)
    try:
        rows = storage.latest_checks(conn)
    finally:
        conn.close()

    if not rows:
        console.print(f"[yellow]No checks recorded in {db}.[/yellow]")
        return

    board = build_leaderboard(rows)[:limit]
    text = render_leaderboard_markdown(board, generated_at=datetime.now(UTC))
    if output:
        Path(output).write_text(text, encoding="utf-8")
        console.print(f"[green]✓[/green] Leaderboard saved to {output}")
    console.print(text)


def _record_check(db_path: str, result: HealthCheckResult) -> None:
    """Save a check to the history database and print what changed since last time."""
    conn = storage.connect(db_path)
    try:
        previous = storage.latest_check(conn, result.dataset.id)
        storage.save_result(conn, result)
    finally:
        conn.close()

    if previous is None:
        console.print("[dim]First recorded check for this dataset.[/dim]")
        return
    diff = storage.compare_checks(previous, storage.to_stored(result))
    console.print(_format_diff(diff))


def _format_diff(diff: storage.CheckDiff) -> str:
    parts = [
        f"errors {diff.error_delta:+d}",
        f"warnings {diff.warning_delta:+d}",
        f"info {diff.info_delta:+d}",
    ]
    if diff.new_issues:
        parts.append("new: " + ", ".join(sorted({issue.code for issue in diff.new_issues})))
    if diff.resolved_issues:
        parts.append(
            "resolved: " + ", ".join(sorted({issue.code for issue in diff.resolved_issues}))
        )
    if not diff.has_changes:
        parts.append("no changes")
    return "Changes vs previous check: " + "; ".join(parts)


async def _run_check(dataset_id: str) -> HealthCheckResult:
    """Run the pipeline for one dataset with a dedicated HTTP client."""
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(DOWNLOAD_TIMEOUT_S), follow_redirects=True
    ) as client:
        return await pipeline.run_check(client, dataset_id)


async def _run_batch(
    *, limit: int, offset: int, order: BatchOrder, concurrency: int
) -> BatchOutcome:
    """Fetch the catalog, rank it and check a slice with a rate-limited client."""
    async with make_client() as client:
        entries = await fetch_catalog(client)
        if order == BatchOrder.downloads:
            entries = await _rank_by_downloads(entries, concurrency)
        ids = [entry.id for entry in entries[offset : offset + limit]]
        logger.info("Checking %s datasets: %s", len(ids), ids)
        return await run_batch(client, ids, concurrency=concurrency)


async def _rank_by_downloads(entries: list[CatalogEntry], concurrency: int) -> list[CatalogEntry]:
    """Rank the catalog by download counters using a dedicated, faster client.

    Metadata payloads are tiny (~10 KB), so the ranking scan uses tighter
    spacing than dataset downloads; the checked datasets themselves still go
    through the polite rate limiter.
    """
    async with make_client(POPULARITY_RATE_INTERVAL_S) as client:
        logger.info("Ranking %s datasets by downloads...", len(entries))
        counts = await fetch_download_counts(
            client,
            [entry.id for entry in entries],
            concurrency=max(concurrency, POPULARITY_CONCURRENCY),
        )
    top = select_top_by_downloads(entries, counts, len(entries))
    logger.info(
        "Top by downloads: %s",
        [f"{e.id}={counts.get(e.id, 0)}" for e in select_top_by_downloads(entries, counts, 5)],
    )
    return top


if __name__ == "__main__":  # pragma: no cover
    app()
