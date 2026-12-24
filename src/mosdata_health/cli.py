"""CLI entry point for mosdata-health.

Usage::

    mosdata-health check 62743
    mosdata-health check 62743 --output report.md
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import typer
from rich.console import Console
from rich.panel import Panel

from mosdata_health.config import DEMO_DATASET_ID, DOWNLOAD_TIMEOUT_S
from mosdata_health.discovery import fetch_dataset_metadata
from mosdata_health.fetcher import fetch_dataset_data
from mosdata_health.linter.runner import run_all_rules
from mosdata_health.models import HealthCheckResult
from mosdata_health.reporter import generate_markdown_report

app = typer.Typer(help="Health checker for data.mos.ru open datasets")
console = Console()


@app.callback()
def main() -> None:
    """Health checker for data.mos.ru open datasets."""


@app.command()
def check(
    dataset_id: str = typer.Argument(
        DEMO_DATASET_ID, help="Dataset ID from data.mos.ru (e.g. 62743)"
    ),
    output: str = typer.Option("report.md", help="Output markdown file"),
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


async def _run_check(dataset_id: str) -> HealthCheckResult:
    """Discovery -> Fetcher -> Linter -> Result, sharing one HTTP client."""
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(DOWNLOAD_TIMEOUT_S), follow_redirects=True
    ) as client:
        console.print("[dim]Fetching metadata from the catalog API...[/dim]")
        dataset = await fetch_dataset_metadata(client, dataset_id)
        console.print(f"[green]✓[/green] Found: {dataset.title}")
        console.print(f"[dim]  Owner: {dataset.owner}[/dim]")
        console.print(f"[dim]  Release: {dataset.release_num}, rows: {dataset.row_count}[/dim]")

        if not dataset.json_url:
            raise RuntimeError(
                f"Dataset {dataset_id} has no published release file in its export manifest."
            )

        console.print("[dim]Downloading dataset file...[/dim]")
        raw = await fetch_dataset_data(client, dataset)
        console.print(
            f"[green]✓[/green] Downloaded {raw.body_bytes:,} bytes in {raw.response_time_ms:.0f} ms"
        )

        console.print("[dim]Running lint rules...[/dim]")
        issues = run_all_rules(raw, dataset)
        console.print(f"[green]✓[/green] Found {len(issues)} issues")

    return HealthCheckResult(
        dataset=dataset,
        raw=raw,
        issues=issues,
        is_healthy=not any(i.severity == "error" for i in issues),
    )


if __name__ == "__main__":  # pragma: no cover
    app()
