"""Automatic Ignore Suggestion — analyze field change patterns and recommend ignore rules.

Scans recent diffs to find fields that change every single run (noise candidates).
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any


async def suggest_ignore_rules(
    db: Any,
    cas: Any,
    dataset_id: str,
    lookback: int = 10,
) -> dict[str, Any]:
    """Analyze recent diffs and suggest fields to ignore.

    Returns: {
        "suggestions": [{"field": str, "change_count": int, "total_diffs": int, "confidence": float, "reason": str}],
        "total_diffs_analyzed": int,
    }
    """
    from sqlalchemy import select
    from traceapi.store.models import Artifact, Run

    runs_q = await db.execute(
        select(Run)
        .where(Run.dataset_id == dataset_id, Run.status == "success")
        .order_by(Run.started_at.desc())
        .limit(lookback)
    )
    runs = runs_q.scalars().all()

    field_change_count: Counter = Counter()
    total_diffs = 0

    for run in runs:
        arts_q = await db.execute(
            select(Artifact).where(Artifact.run_id == run.id, Artifact.type.like("diff_%"))
        )
        for art in arts_q.scalars().all():
            raw = cas.get(art.sha256)
            if not raw:
                continue
            try:
                diff_data = json.loads(raw)
            except json.JSONDecodeError:
                continue

            total_diffs += 1
            changed_fields = _extract_changed_fields(diff_data)
            for field in changed_fields:
                field_change_count[field] += 1

    suggestions = []
    for field, count in field_change_count.most_common(20):
        if total_diffs == 0:
            continue
        confidence = count / total_diffs
        if confidence < 0.7:
            continue

        reason = _classify_noise_field(field, confidence)
        suggestions.append({
            "field": field,
            "change_count": count,
            "total_diffs": total_diffs,
            "confidence": round(confidence, 2),
            "reason": reason,
        })

    return {
        "suggestions": suggestions,
        "total_diffs_analyzed": total_diffs,
    }


def _extract_changed_fields(diff_data: dict) -> set[str]:
    """Extract field names that changed in a diff result."""
    fields: set[str] = set()
    diff_type = diff_data.get("type", "json")

    if diff_type == "table":
        for entry in diff_data.get("modified", []):
            fields.update(entry.get("changes", {}).keys())
    else:
        for change in diff_data.get("changes", []):
            path = change.get("path", "")
            parts = [p for p in path.split("/") if p]
            if parts:
                fields.add(parts[-1])

    return fields


def _classify_noise_field(field: str, confidence: float) -> str:
    """Give a human-readable reason why this field is noise."""
    noise_keywords = {
        "timestamp": "Changes every run (timestamp pattern)",
        "last_updated": "Changes every run (update marker)",
        "updated_at": "Changes every run (update marker)",
        "modified": "Changes every run (modification marker)",
        "session": "Session/token value (ephemeral)",
        "csrf": "CSRF token (ephemeral)",
        "nonce": "Nonce value (ephemeral)",
        "random": "Random value (ephemeral)",
        "cache": "Cache key (ephemeral)",
        "etag": "ETag value (ephemeral)",
    }
    fl = field.lower()
    for kw, reason in noise_keywords.items():
        if kw in fl:
            return reason

    if confidence >= 0.95:
        return f"Changes in {int(confidence*100)}% of runs (always changes)"
    return f"Changes in {int(confidence*100)}% of runs (very frequent)"
