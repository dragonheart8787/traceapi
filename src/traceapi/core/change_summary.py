"""Change Classification — rule-based engine to produce human-readable change summaries.

Given a diff result (JSON or table), outputs structured summary lines like:
  "Price increased: 199 → 249 (row id=SKU-100)"
  "New item added: SKU-8821"
  "Field 'policy_text' modified (23 chars changed)"
"""

from __future__ import annotations

from typing import Any


def summarise_table_diff(diff_data: dict[str, Any]) -> list[dict[str, Any]]:
    """Generate human-readable change entries from a table diff."""
    entries: list[dict[str, Any]] = []
    summary = diff_data.get("summary", {})

    for item in diff_data.get("added", []):
        row = item.get("row", {})
        label = _row_label(item.get("key", "?"), row)
        entries.append({"type": "added", "severity": "info", "message": f"New row added: {label}"})

    for item in diff_data.get("removed", []):
        row = item.get("row", {})
        label = _row_label(item.get("key", "?"), row)
        entries.append({"type": "removed", "severity": "warning", "message": f"Row removed: {label}"})

    for item in diff_data.get("modified", []):
        key = item.get("key", "?")
        changes = item.get("changes", {})
        for col, vals in changes.items():
            old_v, new_v = vals.get("old"), vals.get("new")
            msg = _describe_value_change(col, old_v, new_v, key)
            sev = _infer_severity(col, old_v, new_v)
            entries.append({
                "type": "modified", "severity": sev, "message": msg,
                "field": col, "key": key, "old": old_v, "new": new_v,
            })

    return entries


def summarise_json_diff(diff_data: dict[str, Any]) -> list[dict[str, Any]]:
    """Generate human-readable change entries from a JSON diff."""
    entries: list[dict[str, Any]] = []
    for change in diff_data.get("changes", []):
        op = change.get("op")
        path = change.get("path", "")
        if op == "add":
            entries.append({"type": "added", "severity": "info", "message": f"New value at {path}"})
        elif op == "remove":
            entries.append({"type": "removed", "severity": "warning", "message": f"Removed: {path}"})
        elif op == "replace":
            old_v, new_v = change.get("old"), change.get("new")
            field = path.rsplit("/", 1)[-1] if "/" in path else path
            msg = _describe_value_change(field, old_v, new_v, path)
            sev = _infer_severity(field, old_v, new_v)
            entries.append({
                "type": "modified", "severity": sev, "message": msg,
                "field": field, "old": old_v, "new": new_v,
            })
    return entries


def build_change_summary(diff_data: dict[str, Any]) -> dict[str, Any]:
    """Main entry point: detect diff type and produce summary. Optionally enriches with semantic diff (B1)."""
    diff_type = diff_data.get("type", "json")
    if diff_type == "table":
        entries = summarise_table_diff(diff_data)
    else:
        entries = summarise_json_diff(diff_data)

    summary = diff_data.get("summary", {})
    headline = _build_headline(summary, entries)

    result = {
        "headline": headline,
        "total_changes": len(entries),
        "entries": entries,
        "by_severity": {
            "info": sum(1 for e in entries if e["severity"] == "info"),
            "warning": sum(1 for e in entries if e["severity"] == "warning"),
            "critical": sum(1 for e in entries if e["severity"] == "critical"),
        },
    }
    try:
        from traceapi.core.semantic_diff import enrich_change_summary
        result = enrich_change_summary(result)
    except Exception:
        pass
    return result


# ---- helpers ----

def _row_label(key: str, row: dict) -> str:
    for field in ("name", "title", "label", "description", "slug"):
        if field in row:
            return f"{key} ({row[field]})"
    return key


def _describe_value_change(field: str, old_v: Any, new_v: Any, context: str = "") -> str:
    if isinstance(old_v, (int, float)) and isinstance(new_v, (int, float)):
        direction = "increased" if new_v > old_v else "decreased"
        ctx = f" (row {context})" if context else ""
        return f"{field} {direction}: {old_v} → {new_v}{ctx}"

    if isinstance(old_v, str) and isinstance(new_v, str):
        diff_len = abs(len(new_v) - len(old_v))
        if len(old_v) > 50 or len(new_v) > 50:
            return f"'{field}' text modified ({diff_len} chars difference)"
        return f"'{field}' changed: \"{old_v}\" → \"{new_v}\""

    return f"'{field}' changed: {old_v} → {new_v}"


def _infer_severity(field: str, old_v: Any, new_v: Any) -> str:
    price_fields = {"price", "cost", "amount", "total", "fee", "rate", "salary", "budget"}
    if field.lower() in price_fields or "price" in field.lower():
        return "critical" if isinstance(old_v, (int, float)) and isinstance(new_v, (int, float)) else "warning"

    policy_fields = {"policy", "terms", "tos", "privacy", "eula", "agreement", "disclaimer"}
    if any(kw in field.lower() for kw in policy_fields):
        return "warning"

    return "info"


def _build_headline(summary: dict, entries: list[dict]) -> str:
    parts = []
    added = summary.get("added", 0)
    removed = summary.get("removed", 0)
    modified = summary.get("modified", 0)
    if added:
        parts.append(f"{added} added")
    if removed:
        parts.append(f"{removed} removed")
    if modified:
        parts.append(f"{modified} modified")

    critical = sum(1 for e in entries if e["severity"] == "critical")
    if critical:
        parts.append(f"{critical} critical")

    return ", ".join(parts) if parts else "No changes"
