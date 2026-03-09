"""B1: Semantic Diff — human-readable change insights (trends, clauses, anomalies)."""

from __future__ import annotations

from typing import Any


def infer_trend(old_v: Any, new_v: Any) -> str | None:
    """Infer direction: stricter, looser, up, down."""
    if not isinstance(old_v, (int, float)) or not isinstance(new_v, (int, float)):
        return None
    if new_v > old_v:
        return "up"
    if new_v < old_v:
        return "down"
    return "unchanged"


def infer_clause_direction(old_text: str, new_text: str) -> str | None:
    """Heuristic: longer/more restrictive vs shorter/looser (B1 clause change)."""
    if not isinstance(old_text, str) or not isinstance(new_text, str):
        return None
    old_len, new_len = len(old_text), len(new_text)
    if new_len > old_len * 1.2:
        return "expanded"
    if new_len < old_len * 0.8:
        return "shortened"
    return None


def semantic_change_entry(
    field: str,
    old_v: Any,
    new_v: Any,
    key: str = "",
) -> dict[str, Any]:
    """Produce a semantic change entry with trend/direction."""
    entry: dict[str, Any] = {
        "field": field,
        "old": old_v,
        "new": new_v,
        "key": key or None,
    }
    trend = infer_trend(old_v, new_v)
    if trend:
        entry["trend"] = trend
        if isinstance(old_v, (int, float)) and isinstance(new_v, (int, float)):
            pct = ((new_v - old_v) / old_v * 100) if old_v != 0 else 0
            entry["pct_change"] = round(pct, 2)
    if isinstance(old_v, str) and isinstance(new_v, str):
        direction = infer_clause_direction(old_v, new_v)
        if direction:
            entry["clause_direction"] = direction
    return entry


def enrich_change_summary(summary: dict[str, Any]) -> dict[str, Any]:
    """Enrich change_summary with semantic fields (B1): trend, pct_change, clause_direction."""
    enriched = dict(summary)
    entries = list(enriched.get("entries", []))
    for e in entries:
        if e.get("type") != "modified":
            continue
        old_v, new_v = e.get("old"), e.get("new")
        if old_v is None and new_v is None:
            continue
        sem = semantic_change_entry(
            e.get("field", ""),
            old_v,
            new_v,
            e.get("key", ""),
        )
        if "trend" in sem:
            e["trend"] = sem["trend"]
        if "pct_change" in sem:
            e["pct_change"] = sem["pct_change"]
        if "clause_direction" in sem:
            e["clause_direction"] = sem["clause_direction"]
    enriched["entries"] = entries
    return enriched
