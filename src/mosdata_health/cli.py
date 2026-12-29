"""CLI entry point for mosdata-health.

Usage::

    mosdata-health check 62743
    mosdata-health check 62743 --output report.md
    mosdata-health batch --limit 20 --concurrency 4 --output-dir reports
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

import httpx
import typer
from rich.console import Console
from rich.panel import Panel

from mosdata_health import pipeline
from mosdata_health.batch import BatchOutcome, make_client, run_batch
from mosdata_health.catalog import fetch_catalog
from mosdata_health.config import (
    BATCH_CONCURRENCY,
    DEMO_DATASET_ID,
    DOWNLOAD_TIMEOUT_S,
)
from mosdata_health.models import HealthCheckResult
from mosdata_health.reporter import generate_markdown_report

app = typer.Typer(help="Health checker for data.mos.ru open datasets")
console = Console()


@app.callback()
def main() -> None:
    """Health checker for data.mos.ru open datasets."""


@app.command()
def check(
    dataset_id: Annotated[
        str, typer.Argument(help="Dataset ID from data.mos.ru (e.g. 62743)")
    ] = DEMO_DATASET_ID,
    output: Annotated[str, typer.Option(help="Output markdown file")] = "report.md",
) -> None:
    """Run a health check on a single dataset and produce a Markdown report."""
    console.print(Panel(f"[bold]Checking dataset {dataset_id}...[/bold]", expand=False))
    try:
        result = asyncio.run(_run_check(dataset_id))
    except (httpx.HTTPError, RuntimeError, ValueError) as e:
        console.print(f"[bold red]✗ Error:[/bold red] {e}")
        raise typer.Exit(1) from e

    Path(output).write_text(generate_markdown_report(result), encoding="utf-8")
    console.print(f"[green]✓[/green] Report saved to {output}")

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
    limit: Annotated[int, typer.Option(help="How many catalog entries to check")] = 10,
    offset: Annotated[int, typer.Option(help="Skip this many catalog entries")] = 0,
    concurrency: Annotated[
        int, typer.Option(help="Datasets checked at the same time")
    ] = BATCH_CONCURRENCY,
    output_dir: Annotated[str, typer.Option(help="Directory for per-dataset reports")] = "reports",
) -> None:
    """Check a slice of the catalog and write one Markdown report per dataset."""
    try:
        outcome = asyncio.run(_run_batch(limit=limit, offset=offset, concurrency=concurrency))
    except (httpx.HTTPError, RuntimeError, ValueError) as e:
        console.print(f"[bold red]✗ Error:[/bold red] {e}")
        raise typer.Exit(1) from e

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for result in outcome.results:
        report = generate_markdown_report(result)
        (out_dir / f"{result.dataset.id}.md").write_text(report, encoding="utf-8")

    console.print(
        f"Checked {outcome.total} datasets: {outcome.healthy_count} healthy, "
        f"{outcome.unhealthy_count} unhealthy, {len(outcome.failures)} failed"
    )
    for failure in outcome.failures:
        console.print(f"[red]✗[/red] {failure.dataset_id}: {failure.error}")


async def _run_check(dataset_id: str) -> HealthCheckResult:
    """Run the pipeline for one dataset with a dedicated HTTP client."""
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(DOWNLOAD_TIMEOUT_S), follow_redirects=True
    ) as client:
        return await pipeline.run_check(client, dataset_id)


async def _run_batch(*, limit: int, offset: int, concurrency: int) -> BatchOutcome:
    """Fetch the catalog and check a slice of it with a rate-limited client."""
    async with make_client() as client:
        entries = await fetch_catalog(client)
        ids = [entry.id for entry in entries[offset : offset + limit]]
        return await run_batch(client, ids, concurrency=concurrency)


if __name__ == "__main__":  # pragma: no cover
    app()
