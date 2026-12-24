"""Linter runner: apply the rules to a response and collect the issues.

Most rules are pure ``(RawResponse) -> list[LintIssue]`` functions. The schema
check also needs the declared column list, so the runner takes the dataset too.
"""

from __future__ import annotations

from mosdata_health.linter.rules import (
    rule_content_type_must_be_json,
    rule_mos_ru_cells_structure,
    rule_payload_must_be_valid_json,
    rule_payload_must_not_be_empty,
    rule_schema_columns_present,
)
from mosdata_health.models import Dataset, LintIssue, RawResponse


def run_all_rules(raw: RawResponse, dataset: Dataset | None = None) -> list[LintIssue]:
    """Apply every lint rule to a raw response.

    Args:
        raw: ``RawResponse`` produced by the fetcher.
        dataset: Optional metadata; when given, the declared columns are checked
            against the actual payload.

    Returns:
        All issues found; an empty list means the dataset passed every rule.
    """
    issues: list[LintIssue] = []
    for rule in (
        rule_content_type_must_be_json,
        rule_payload_must_be_valid_json,
        rule_payload_must_not_be_empty,
        rule_mos_ru_cells_structure,
    ):
        issues.extend(rule(raw))

    if dataset is not None:
        issues.extend(rule_schema_columns_present(raw, dataset.columns))

    return issues
