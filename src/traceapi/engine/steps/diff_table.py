"""Table diff step — row-level comparison using a row key. Truncates sections to avoid OOM."""

from __future__ import annotations

from typing import Any

from traceapi.config import settings
from traceapi.core.cas import CAS
from traceapi.core.hashing import canonical_json, sha256_bytes
from traceapi.engine.steps.diff_json import DiffResult

DIFF_MAX_ITEMS = 5000


def _row_key_value(row: dict, key_cols: list[str]) -> str:
    return "|".join(str(row.get(k, "")) for k in key_cols)


def execute_diff_table(
    old_rows: list[dict[str, Any]],
    new_rows: list[dict[str, Any]],
    row_key: list[str],
    cas: CAS,
) -> DiffResult:
    """Compute table diff by aligning rows on key columns."""
    old_index: dict[str, dict] = {}
    for r in old_rows:
        k = _row_key_value(r, row_key)
        old_index[k] = r

    new_index: dict[str, dict] = {}
    for r in new_rows:
        k = _row_key_value(r, row_key)
        new_index[k] = r

    max_items = getattr(settings, "diff_max_items_per_section", DIFF_MAX_ITEMS)
    added: list[dict] = []
    removed: list[dict] = []
    modified: list[dict] = []

    for k, row in new_index.items():
        if len(added) >= max_items and len(modified) >= max_items:
            break
        if k not in old_index:
            if len(added) < max_items:
                added.append({"key": k, "row": row})
        else:
            old_row = old_index[k]
            changed_cols = {}
            for col in set(old_row.keys()) | set(row.keys()):
                old_val = old_row.get(col)
                new_val = row.get(col)
                if old_val != new_val:
                    changed_cols[col] = {"old": old_val, "new": new_val}
            if changed_cols and len(modified) < max_items:
                modified.append({"key": k, "changes": changed_cols})

    for k, row in old_index.items():
        if k not in new_index:
            if len(removed) < max_items:
                removed.append({"key": k, "row": row})

    total_added = sum(1 for k in new_index if k not in old_index)
    total_removed = sum(1 for k in old_index if k not in new_index)
    def _row_modified(k: str) -> bool:
        if k not in old_index:
            return False
        o, n = old_index[k], new_index[k]
        for c in set(o) | set(n):
            if o.get(c) != n.get(c):
                return True
        return False

    total_modified = sum(1 for k in new_index if _row_modified(k))
    truncated = (
        total_added > len(added) or total_removed > len(removed) or total_modified > len(modified)
    )

    diff_data = {
        "type": "table",
        "row_key": row_key,
        "summary": {
            "added": total_added,
            "removed": total_removed,
            "modified": total_modified,
            "total_old_rows": len(old_rows),
            "total_new_rows": len(new_rows),
            "truncated": truncated,
        },
        "added": added,
        "removed": removed,
        "modified": modified,
    }

    diff_bytes = canonical_json(diff_data).encode("utf-8")
    digest = sha256_bytes(diff_bytes)
    cas.put(diff_bytes)

    return DiffResult(diff_data=diff_data, diff_bytes=diff_bytes, diff_sha256=digest)
