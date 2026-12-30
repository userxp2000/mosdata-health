"""Leaderboard: per-owner aggregates of the latest checks.

Owners are ranked best first: higher share of healthy datasets, then fewer
errors and warnings, then alphabetically.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime

from pydantic import BaseModel

from mosdata_health.storage import StoredCheck


class OwnerStats(BaseModel):
    """Aggregated numbers for one owner (department)."""

    owner: str
    datasets: int = 0
    healthy: int = 0
    unhealthy: int = 0
    errors: int = 0
    warnings: int = 0
    avg_response_ms: float = 0.0

    @property
    def health_rate(self) -> float:
        return self.healthy / self.datasets if self.datasets else 0.0


def build_leaderboard(checks: Sequence[StoredCheck]) -> list[OwnerStats]:
    """Aggregate checks by owner and rank them best first."""
    buckets: dict[str, list[StoredCheck]] = defaultdict(list)
    for check in checks:
        buckets[check.owner].append(check)

    stats: list[OwnerStats] = []
    for owner, items in buckets.items():
        stats.append(
            OwnerStats(
                owner=owner,
                datasets=len(items),
                healthy=sum(1 for c in items if c.is_healthy),
                unhealthy=sum(1 for c in items if not c.is_healthy),
                errors=sum(c.error_count for c in items),
                warnings=sum(c.warning_count for c in items),
                avg_response_ms=sum(c.response_time_ms for c in items) / len(items),
            )
        )
    return sorted(stats, key=lambda s: (-s.health_rate, s.errors, s.warnings, s.owner))


def render_leaderboard_markdown(stats: Sequence[OwnerStats], *, generated_at: datetime) -> str:
    """Render the leaderboard as a Markdown table."""
    lines = [
        "# data.mos.ru Owner Leaderboard",
        "",
        f"*Generated at {generated_at:%Y-%m-%d %H:%M:%S %Z}*",
        "",
    ]
    if not stats:
        lines.append("No checks recorded yet.")
        lines.append("")
        return "\n".join(lines)

    lines.append(
        "| # | Owner | Datasets | Healthy | Unhealthy | Errors | Warnings | Avg response | Health |"
    )
    lines.append(
        "|---|-------|----------|---------|-----------|--------|----------|--------------|--------|"
    )
    for rank, item in enumerate(stats, start=1):
        lines.append(
            f"| {rank} | {item.owner} | {item.datasets} | {item.healthy} | {item.unhealthy} "
            f"| {item.errors} | {item.warnings} | {item.avg_response_ms:.0f} ms "
            f"| {item.health_rate:.0%} |"
        )
    lines.append("")
    return "\n".join(lines)
