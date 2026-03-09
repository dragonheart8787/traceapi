"""Noise filtering — apply ignore rules to diff results to suppress false positives.

Supports:
  - ignore_fields: exact field names to strip before comparison
  - ignore_regex: regex patterns for field names to strip
  - ignore_selectors: CSS-class-based fields (for HTML tables with class-annotated headers)
  - significance_threshold: minimum change ratio (0.0–1.0) to consider "significant"
"""

from __future__ import annotations

import re
from typing import Any


class IgnoreRules:
    """Dataset-level rules for suppressing noise in diff output."""

    def __init__(
        self,
        ignore_fields: list[str] | None = None,
        ignore_regex: list[str] | None = None,
        ignore_selectors: list[str] | None = None,
        significance_threshold: float = 0.0,
    ):
        self.ignore_fields = set(ignore_fields or [])
        self.ignore_regex = [re.compile(p) for p in (ignore_regex or [])]
        self.ignore_selectors = set(ignore_selectors or [])
        self.significance_threshold = significance_threshold

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> IgnoreRules:
        if not d:
            return cls()
        return cls(
            ignore_fields=d.get("ignore_fields"),
            ignore_regex=d.get("ignore_regex"),
            ignore_selectors=d.get("ignore_selectors"),
            significance_threshold=d.get("significance_threshold", 0.0),
        )

    def should_ignore_field(self, field_name: str) -> bool:
        if field_name in self.ignore_fields:
            return True
        if field_name in self.ignore_selectors:
            return True
        return any(rx.search(field_name) for rx in self.ignore_regex)


def filter_rows_for_diff(
    rows: list[dict[str, Any]],
    rules: IgnoreRules,
) -> list[dict[str, Any]]:
    """Strip ignored fields from each row before comparison."""
    if not rules.ignore_fields and not rules.ignore_regex and not rules.ignore_selectors:
        return rows
    out = []
    for row in rows:
        filtered = {k: v for k, v in row.items() if not rules.should_ignore_field(k)}
        out.append(filtered)
    return out


def filter_json_diff_changes(
    changes: list[dict[str, Any]],
    rules: IgnoreRules,
) -> list[dict[str, Any]]:
    """Remove diff changes that touch ignored fields."""
    if not rules.ignore_fields and not rules.ignore_regex and not rules.ignore_selectors:
        return changes
    out = []
    for c in changes:
        path: str = c.get("path", "")
        parts = [p for p in path.split("/") if p]
        if parts and rules.should_ignore_field(parts[-1]):
            continue
        if any(rules.should_ignore_field(p) for p in parts):
            continue
        out.append(c)
    return out


def filter_table_diff(
    diff_data: dict[str, Any],
    rules: IgnoreRules,
) -> dict[str, Any]:
    """Remove ignored field changes from table diff modified entries."""
    if not rules.ignore_fields and not rules.ignore_regex and not rules.ignore_selectors:
        return diff_data

    modified = diff_data.get("modified", [])
    new_modified = []
    for entry in modified:
        changes = entry.get("changes", {})
        filtered_changes = {k: v for k, v in changes.items() if not rules.should_ignore_field(k)}
        if filtered_changes:
            new_modified.append({**entry, "changes": filtered_changes})

    diff_data = {**diff_data, "modified": new_modified}
    diff_data["summary"] = {
        **diff_data.get("summary", {}),
        "modified": len(new_modified),
    }
    return diff_data


def is_significant(
    diff_data: dict[str, Any],
    rules: IgnoreRules,
    total_rows: int,
) -> bool:
    """Check whether the diff crosses the significance threshold."""
    if rules.significance_threshold <= 0:
        return True
    if total_rows <= 0:
        return True

    summary = diff_data.get("summary", {})
    total_changes = (
        summary.get("added", 0) + summary.get("removed", 0) + summary.get("modified", 0)
    )
    ratio = total_changes / total_rows
    return ratio >= rules.significance_threshold
