"""SQLite history of health checks and "before / after" comparison.

One row per check: dataset identity, verdict, counts, response metrics and the
full list of issues as JSON. Comparisons work on issue multisets, so a repeated
issue is matched one-to-one and only genuinely new or fixed findings show up.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field

from mosdata_health.models import HealthCheckResult, LintIssue
from mosdata_health.owners import UNKNOWN_OWNER

_COLUMN_NAMES = (
    "id",
    "dataset_id",
    "title",
    "owner",
    "checked_at",
    "is_healthy",
    "error_count",
    "warning_count",
    "info_count",
    "http_status",
    "response_time_ms",
    "body_bytes",
    "issues",
)
_COLUMNS = ", ".join(_COLUMN_NAMES)
_COLUMNS_C = ", ".join(f"c.{name}" for name in _COLUMN_NAMES)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dataset_id TEXT NOT NULL,
    title TEXT NOT NULL,
    owner TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    is_healthy INTEGER NOT NULL,
    error_count INTEGER NOT NULL,
    warning_count INTEGER NOT NULL,
    info_count INTEGER NOT NULL,
    http_status INTEGER NOT NULL,
    response_time_ms REAL NOT NULL,
    body_bytes INTEGER NOT NULL,
    issues TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_checks_dataset ON checks (dataset_id, id);
"""


class StoredCheck(BaseModel):
    """One persisted check."""

    id: int | None = None
    dataset_id: str
    title: str = ""
    owner: str = UNKNOWN_OWNER
    checked_at: datetime
    is_healthy: bool
    error_count: int = 0
    warning_count: int = 0
    info_count: int = 0
    http_status: int = 0
    response_time_ms: float = 0.0
    body_bytes: int = 0
    issues: list[LintIssue] = Field(default_factory=list)


class CheckDiff(BaseModel):
    """What changed between two consecutive checks of the same dataset."""

    previous_healthy: bool
    current_healthy: bool
    new_issues: list[LintIssue] = Field(default_factory=list)
    resolved_issues: list[LintIssue] = Field(default_factory=list)
    error_delta: int = 0
    warning_delta: int = 0
    info_delta: int = 0

    @property
    def status_changed(self) -> bool:
        return self.previous_healthy != self.current_healthy

    @property
    def has_changes(self) -> bool:
        return bool(
            self.new_issues
            or self.resolved_issues
            or self.error_delta
            or self.warning_delta
            or self.info_delta
        )


def connect(db_path: str | Path) -> sqlite3.Connection:
    """Open (or create) the history database and ensure the schema exists."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


def to_stored(result: HealthCheckResult) -> StoredCheck:
    """Convert a fresh check result into a ``StoredCheck`` (row ID unset)."""
    return StoredCheck(
        dataset_id=result.dataset.id,
        title=result.dataset.title,
        owner=result.dataset.owner,
        checked_at=result.checked_at,
        is_healthy=result.is_healthy,
        error_count=result.error_count,
        warning_count=result.warning_count,
        info_count=result.info_count,
        http_status=result.raw.http_status,
        response_time_ms=result.raw.response_time_ms,
        body_bytes=result.raw.body_bytes,
        issues=list(result.issues),
    )


def save_result(conn: sqlite3.Connection, result: HealthCheckResult) -> int:
    """Persist a check result and return its row ID."""
    cursor = conn.execute(
        "INSERT INTO checks (dataset_id, title, owner, checked_at, is_healthy, error_count, "
        "warning_count, info_count, http_status, response_time_ms, body_bytes, issues) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            result.dataset.id,
            result.dataset.title,
            result.dataset.owner,
            result.checked_at.isoformat(),
            int(result.is_healthy),
            result.error_count,
            result.warning_count,
            result.info_count,
            result.raw.http_status,
            result.raw.response_time_ms,
            result.raw.body_bytes,
            json.dumps([issue.model_dump() for issue in result.issues], ensure_ascii=False),
        ),
    )
    conn.commit()
    return int(cursor.lastrowid or 0)


def latest_check(conn: sqlite3.Connection, dataset_id: str) -> StoredCheck | None:
    """Return the newest check for a dataset, or ``None``."""
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM checks WHERE dataset_id = ? ORDER BY id DESC LIMIT 1",
        (dataset_id,),
    ).fetchone()
    return _to_check(row) if row is not None else None


def previous_check(conn: sqlite3.Connection, dataset_id: str, before_id: int) -> StoredCheck | None:
    """Return the newest check of a dataset older than ``before_id``."""
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM checks WHERE dataset_id = ? AND id < ? ORDER BY id DESC LIMIT 1",
        (dataset_id, before_id),
    ).fetchone()
    return _to_check(row) if row is not None else None


def load_history(
    conn: sqlite3.Connection, dataset_id: str, limit: int | None = None
) -> list[StoredCheck]:
    """Return checks of a dataset, newest first."""
    sql = f"SELECT {_COLUMNS} FROM checks WHERE dataset_id = ? ORDER BY id DESC"
    params: list[object] = [dataset_id]
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    rows = conn.execute(sql, params).fetchall()
    return [_to_check(row) for row in rows]


def latest_checks(conn: sqlite3.Connection) -> list[StoredCheck]:
    """Return the newest check of every dataset, ordered by dataset ID."""
    rows = conn.execute(
        f"SELECT {_COLUMNS_C} FROM checks c "
        "JOIN (SELECT dataset_id, MAX(id) AS max_id FROM checks GROUP BY dataset_id) latest "
        "ON c.id = latest.max_id ORDER BY c.dataset_id"
    ).fetchall()
    return [_to_check(row) for row in rows]


def compare_checks(previous: StoredCheck, current: StoredCheck) -> CheckDiff:
    """Diff two checks of the same dataset: new issues, resolved issues, count deltas."""
    previous_keys = Counter(_issue_key(issue) for issue in previous.issues)
    current_keys = Counter(_issue_key(issue) for issue in current.issues)

    new_issues: list[LintIssue] = []
    for issue in current.issues:
        key = _issue_key(issue)
        if previous_keys[key] > 0:
            previous_keys[key] -= 1
        else:
            new_issues.append(issue)

    resolved_issues: list[LintIssue] = []
    for issue in previous.issues:
        key = _issue_key(issue)
        if current_keys[key] > 0:
            current_keys[key] -= 1
        else:
            resolved_issues.append(issue)

    return CheckDiff(
        previous_healthy=previous.is_healthy,
        current_healthy=current.is_healthy,
        new_issues=new_issues,
        resolved_issues=resolved_issues,
        error_delta=current.error_count - previous.error_count,
        warning_delta=current.warning_count - previous.warning_count,
        info_delta=current.info_count - previous.info_count,
    )


def _issue_key(issue: LintIssue) -> tuple[str, str, str | None]:
    return (issue.code, issue.message, issue.json_path)


def _to_check(row: sqlite3.Row) -> StoredCheck:
    issues = json.loads(str(row["issues"]))
    return StoredCheck(
        id=int(row["id"]),
        dataset_id=str(row["dataset_id"]),
        title=str(row["title"]),
        owner=str(row["owner"]),
        checked_at=datetime.fromisoformat(str(row["checked_at"])),
        is_healthy=bool(row["is_healthy"]),
        error_count=int(row["error_count"]),
        warning_count=int(row["warning_count"]),
        info_count=int(row["info_count"]),
        http_status=int(row["http_status"]),
        response_time_ms=float(row["response_time_ms"]),
        body_bytes=int(row["body_bytes"]),
        issues=[LintIssue.model_validate(item) for item in issues],
    )
