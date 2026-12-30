"""Tests for the per-owner leaderboard."""

from __future__ import annotations

from datetime import UTC, datetime

from mosdata_health.leaderboard import (
    OwnerStats,
    build_leaderboard,
    render_leaderboard_markdown,
)
from mosdata_health.storage import StoredCheck


def check(
    owner: str,
    *,
    healthy: bool = True,
    errors: int = 0,
    warnings: int = 0,
    ms: float = 100.0,
) -> StoredCheck:
    return StoredCheck(
        dataset_id="1",
        owner=owner,
        checked_at=datetime(2026, 12, 24, tzinfo=UTC),
        is_healthy=healthy,
        error_count=errors,
        warning_count=warnings,
        response_time_ms=ms,
    )


class TestBuildLeaderboard:
    def test_empty(self) -> None:
        assert build_leaderboard([]) == []

    def test_groups_by_owner_and_ranks(self) -> None:
        checks = [
            check("ДТИ", healthy=True, warnings=1, ms=100.0),
            check("ДТИ", healthy=False, errors=2, ms=300.0),
            check("ДЗМ", healthy=True, ms=200.0),
            check("ДЗМ", healthy=True, ms=400.0),
        ]

        stats = build_leaderboard(checks)

        assert [s.owner for s in stats] == ["ДЗМ", "ДТИ"]
        dti = stats[1]
        assert dti.datasets == 2
        assert dti.healthy == 1
        assert dti.unhealthy == 1
        assert dti.errors == 2
        assert dti.warnings == 1
        assert dti.avg_response_ms == 200.0
        assert dti.health_rate == 0.5

    def test_ties_are_broken_by_errors_then_warnings_then_name(self) -> None:
        checks = [
            check("Б", healthy=True, errors=1),
            check("А", healthy=True, errors=1),
            check("В", healthy=True, errors=0, warnings=2),
            check("Г", healthy=True, errors=0, warnings=1),
        ]
        assert [s.owner for s in build_leaderboard(checks)] == ["Г", "В", "А", "Б"]

    def test_health_rate_without_datasets(self) -> None:
        assert OwnerStats(owner="X").health_rate == 0.0


class TestRender:
    def test_renders_table(self) -> None:
        stats = build_leaderboard([check("ДТИ", warnings=1), check("ДЗМ")])
        markdown = render_leaderboard_markdown(
            stats, generated_at=datetime(2026, 12, 24, 10, 0, tzinfo=UTC)
        )
        assert "# data.mos.ru Owner Leaderboard" in markdown
        assert "| # | Owner | Datasets | Healthy | Unhealthy | Errors | Warnings |" in markdown
        assert "| 1 | ДЗМ | 1 | 1 | 0 | 0 | 0 | 100 ms | 100% |" in markdown
        assert "| 2 | ДТИ | 1 | 1 | 0 | 0 | 1 | 100 ms | 100% |" in markdown

    def test_empty_state(self) -> None:
        markdown = render_leaderboard_markdown([], generated_at=datetime(2026, 12, 24, tzinfo=UTC))
        assert "No checks recorded yet." in markdown
