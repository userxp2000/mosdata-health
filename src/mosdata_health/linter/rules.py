"""Lint rules for data.mos.ru datasets.

Every rule is a pure function ``(RawResponse) -> list[LintIssue]``, which makes
the rules trivially testable and composable. Rules are ordered: critical errors
first, then warnings, then informational findings.

Facts about the payload (row count, first row, union of columns) are computed
once by ``_scan`` and cached on the response, so a large streamed file is
parsed a single time no matter how many rules need it.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from pathlib import Path

from mosdata_health.jsonstream import iter_json_array
from mosdata_health.models import LintIssue, PayloadScan, RawResponse

Rule = Callable[[RawResponse], list[LintIssue]]


def _scan(raw: RawResponse) -> PayloadScan:
    """Return the cached payload summary, computing it on first use."""
    if raw._scan is not None:
        return raw._scan
    if not raw.is_json_content_type:
        scan = PayloadScan()
    elif raw.payload_path is not None:
        scan = _scan_file(raw.payload_path)
    else:
        scan = _scan_text(raw.payload)
    raw._scan = scan
    return scan


def _scan_text(text: str) -> PayloadScan:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        return PayloadScan(
            parse_error=f"JSON parse error at line {e.lineno}, column {e.colno}: {e.msg}"
        )
    if not isinstance(data, list):
        return PayloadScan(is_empty=data in (None, {}))
    return _summarize(data)


def _scan_file(path: Path) -> PayloadScan:
    scan = PayloadScan(is_list=True)
    try:
        for index, row in enumerate(iter_json_array(path)):
            if index == 0 and isinstance(row, dict):
                scan.first_row = row
            _add_row_columns(scan, row)
            scan.row_count += 1
    except json.JSONDecodeError as e:
        return PayloadScan(parse_error=f"JSON parse error: {e.msg}")
    scan.is_empty = scan.row_count == 0
    return scan


def _summarize(rows: list[object]) -> PayloadScan:
    scan = PayloadScan(is_list=True, is_empty=not rows, row_count=len(rows))
    if rows and isinstance(rows[0], dict):
        scan.first_row = rows[0]
    for row in rows:
        _add_row_columns(scan, row)
    return scan


def _add_row_columns(scan: PayloadScan, row: object) -> None:
    """Collect the column names a row exposes (``Cells`` aware)."""
    if not isinstance(row, dict):
        return
    cells = row.get("Cells")
    if isinstance(cells, dict):
        scan.columns.update(cells.keys())
    else:
        scan.columns.update(row.keys())


def rule_content_type_must_be_json(raw: RawResponse) -> list[LintIssue]:
    """E001: JSON was expected but something else came back (often an HTML error page)."""
    if raw.is_json_content_type:
        return []
    return [
        LintIssue(
            code="E001_CONTENT_TYPE_MISMATCH",
            severity="error",
            message=(
                f"Expected application/json, got {raw.content_type!r}. "
                "This usually means the endpoint returns an HTML error page."
            ),
        )
    ]


def rule_payload_must_be_valid_json(raw: RawResponse) -> list[LintIssue]:
    """E002: Body is not parseable as JSON (encoding issues, truncated response, BOM)."""
    if not raw.is_json_content_type:
        return []  # already reported by E001
    scan = _scan(raw)
    if scan.parse_error is None:
        return []
    return [
        LintIssue(
            code="E002_INVALID_JSON",
            severity="error",
            message=scan.parse_error,
        )
    ]


def rule_payload_must_not_be_empty(raw: RawResponse) -> list[LintIssue]:
    """W001: JSON is valid but empty (null, [], {}). Often a sign of a broken export."""
    scan = _scan(raw)
    if scan.parse_error is not None or not scan.is_empty:
        return []
    return [
        LintIssue(
            code="W001_EMPTY_PAYLOAD",
            severity="warning",
            message="JSON payload is empty. The dataset may be unpublished or broken.",
        )
    ]


def rule_mos_ru_cells_structure(raw: RawResponse) -> list[LintIssue]:
    """I001/W002/I002: document the payload shape of a data.mos.ru dataset.

    Two shapes are observed in the wild:
    - a flat array of row objects whose keys match ``version.attributes``;
    - an array of ``{"id": N, "Cells": {...}}`` objects (the older export style).

    Both are reported as information, never as an error.
    """
    scan = _scan(raw)
    if scan.parse_error is not None or not scan.is_list or scan.row_count == 0:
        return []

    first = scan.first_row
    if first is None:
        return []

    issues: list[LintIssue] = []

    if "Cells" in first:
        cells = first["Cells"]
        if isinstance(cells, dict):
            issues.append(
                LintIssue(
                    code="I001_MOS_RU_CELLS_PATTERN",
                    severity="info",
                    message=(
                        f"Dataset uses the 'Cells' nesting pattern. "
                        f"Found {scan.row_count} rows, the first row has {len(cells)} cells."
                    ),
                    json_path="[0].Cells",
                )
            )
        else:
            issues.append(
                LintIssue(
                    code="W002_CELLS_NOT_DICT",
                    severity="warning",
                    message="Field 'Cells' exists but is not an object. Unusual structure.",
                    json_path="[0].Cells",
                )
            )
        return issues

    # Flat rows: report the column layout as information.
    issues.append(
        LintIssue(
            code="I001_FLAT_ROWS_PATTERN",
            severity="info",
            message=(
                f"Dataset is a flat array of row objects. "
                f"Found {scan.row_count} rows with {len(first)} columns."
            ),
            json_path="[0]",
        )
    )

    if "global_id" in first:
        issues.append(
            LintIssue(
                code="I002_GLOBAL_ID_PRESENT",
                severity="info",
                message="Dataset includes a 'global_id' field (mos.ru convention).",
                json_path="[0].global_id",
            )
        )

    return issues


def rule_schema_columns_present(
    raw: RawResponse, declared_columns: Sequence[str]
) -> list[LintIssue]:
    """W003: a column declared in ``version.attributes`` is absent from every row.

    Observed on dataset 62743: the structure declares ``ID`` but no row carries it.
    Consumers that read the declared schema instead of the payload break on this.
    """
    if not declared_columns:
        return []

    scan = _scan(raw)
    if scan.parse_error is not None or not scan.is_list or scan.row_count == 0:
        return []

    missing = [c for c in declared_columns if c not in scan.columns]
    if not missing:
        return []

    return [
        LintIssue(
            code="W003_SCHEMA_COLUMN_MISSING",
            severity="warning",
            message=(
                f"{len(missing)} of {len(declared_columns)} declared columns are absent from the "
                f"payload: {', '.join(missing)}. Consumers relying on the declared structure "
                "will not find these fields."
            ),
            json_path="[0]",
        )
    ]


# Registry: order matters for clean reporting.
ALL_RULES: list[Rule] = [
    rule_content_type_must_be_json,
    rule_payload_must_be_valid_json,
    rule_payload_must_not_be_empty,
    rule_mos_ru_cells_structure,
]
