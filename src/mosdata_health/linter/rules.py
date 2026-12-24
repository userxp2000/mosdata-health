"""Lint rules for data.mos.ru datasets.

Every rule is a pure function ``(RawResponse) -> list[LintIssue]``, which makes
the rules trivially testable and composable. Rules are ordered: critical errors
first, then warnings, then informational findings.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence

from mosdata_health.models import LintIssue, RawResponse

Rule = Callable[[RawResponse], list[LintIssue]]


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
    try:
        json.loads(raw.payload)
    except json.JSONDecodeError as e:
        return [
            LintIssue(
                code="E002_INVALID_JSON",
                severity="error",
                message=f"JSON parse error at line {e.lineno}, column {e.colno}: {e.msg}",
            )
        ]
    return []


def rule_payload_must_not_be_empty(raw: RawResponse) -> list[LintIssue]:
    """W001: JSON is valid but empty (null, [], {}). Often a sign of a broken export."""
    data = _load(raw)
    if data is _UNPARSEABLE:
        return []
    if data in (None, [], {}):
        return [
            LintIssue(
                code="W001_EMPTY_PAYLOAD",
                severity="warning",
                message="JSON payload is empty. The dataset may be unpublished or broken.",
            )
        ]
    return []


def rule_mos_ru_cells_structure(raw: RawResponse) -> list[LintIssue]:
    """I001/W002/I002: document the payload shape of a data.mos.ru dataset.

    Two shapes are observed in the wild:
    - a flat array of row objects whose keys match ``version.attributes``;
    - an array of ``{"id": N, "Cells": {...}}`` objects (the older export style).

    Both are reported as information, never as an error.
    """
    data = _load(raw)
    if data is _UNPARSEABLE or not isinstance(data, list) or not data:
        return []

    first = data[0]
    if not isinstance(first, dict):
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
                        f"Found {len(data)} rows, the first row has {len(cells)} cells."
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
                f"Found {len(data)} rows with {len(first)} columns."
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

    data = _load(raw)
    if data is _UNPARSEABLE or not isinstance(data, list) or not data:
        return []

    present: set[str] = set()
    for row in data:
        if not isinstance(row, dict):
            continue
        if "Cells" in row and isinstance(row["Cells"], dict):
            present.update(row["Cells"].keys())
        else:
            present.update(row.keys())

    missing = [c for c in declared_columns if c not in present]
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


# Sentinel: payload could not be parsed (already covered by E002).
_UNPARSEABLE = object()


def _load(raw: RawResponse) -> object:
    """Parse the payload, skipping rules that only apply to valid JSON."""
    if not raw.is_json_content_type:
        return _UNPARSEABLE
    try:
        return json.loads(raw.payload)
    except json.JSONDecodeError:
        return _UNPARSEABLE


# Registry: order matters for clean reporting.
ALL_RULES: list[Rule] = [
    rule_content_type_must_be_json,
    rule_payload_must_be_valid_json,
    rule_payload_must_not_be_empty,
    rule_mos_ru_cells_structure,
]
