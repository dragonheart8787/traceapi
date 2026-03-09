"""Predictive Change Modeling — predict when/which fields will change, major events.

Uses historical change alerts and diff data to:
  - Estimate change interval (e.g. "~14 days")
  - Predict next change window (e.g. "likely within 2 days")
  - Identify fields most likely to change
  - Detect proximity to major events (drift burst = schema change coming)
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any


def _parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        if "T" in s and "Z" in s:
            return datetime.fromisoformat(s.replace("Z", "+00:00"))
        if "T" in s:
            return datetime.fromisoformat(s)
        return datetime.fromisoformat(s + "T00:00:00+00:00")
    except ValueError:
        return None


async def predict_changes(
    db: Any,
    cas: Any,
    dataset_id: str,
    lookback_days: int = 90,
) -> dict[str, Any]:
    """Produce predictive change model for a dataset."""
    from sqlalchemy import select
    from traceapi.store.models import Alert, Artifact, Diff, Run

    cutoff = datetime.now(timezone.utc) - timedelta(days=lookback_days)
    cutoff_str = cutoff.isoformat()

    change_alerts_q = await db.execute(
        select(Alert.run_id, Alert.created_at, Alert.detail)
        .where(
            Alert.dataset_id == dataset_id,
            Alert.alert_type == "change",
            Alert.created_at >= cutoff_str,
        )
        .order_by(Alert.created_at.asc())
    )
    change_alerts = change_alerts_q.all()

    drift_alerts_q = await db.execute(
        select(Alert.created_at)
        .where(
            Alert.dataset_id == dataset_id,
            Alert.alert_type == "drift",
            Alert.created_at >= cutoff_str,
        )
    )
    drift_times = [_parse_iso(r[0]) for r in drift_alerts_q.all() if r[0]]

    # Change intervals (days between consecutive changes)
    change_times: list[datetime] = []
    for _, created, _ in change_alerts:
        dt = _parse_iso(created)
        if dt:
            change_times.append(dt)
    change_times.sort()

    intervals_days: list[float] = []
    for i in range(1, len(change_times)):
        delta = (change_times[i] - change_times[i - 1]).total_seconds() / 86400
        if 0 < delta < 365:  # sane range
            intervals_days.append(delta)

    avg_interval = sum(intervals_days) / len(intervals_days) if intervals_days else None
    last_change = change_times[-1] if change_times else None
    now = datetime.now(timezone.utc)

    next_change_days: float | None = None
    next_change_confidence: float = 0.0
    if avg_interval and last_change:
        days_since_last = (now - last_change).total_seconds() / 86400
        next_change_days = max(0, avg_interval - days_since_last)
        std_interval = (
            (sum((d - avg_interval) ** 2 for d in intervals_days) / len(intervals_days)) ** 0.5
            if len(intervals_days) > 1 else avg_interval * 0.3
        )
        next_change_confidence = 0.5 + 0.5 * min(1.0, 1 - (std_interval / max(avg_interval, 0.1)))

    # Fields most likely to change (from diff artifacts)
    field_change_count: Counter[str] = Counter()
    runs_with_changes = {r[0] for r in change_alerts if r[0]}
    for run_id in list(runs_with_changes)[:50]:
        arts_q = await db.execute(
            select(Artifact).where(Artifact.run_id == run_id, Artifact.type.like("diff_%"))
        )
        for art in arts_q.scalars().all():
            raw = cas.get(art.sha256)
            if not raw:
                continue
            try:
                diff_data = json.loads(raw)
            except json.JSONDecodeError:
                continue
            fields = _extract_changed_fields(diff_data)
            for f in fields:
                field_change_count[f] += 1

    fields_most_likely = [
        {"field": f, "change_count": c}
        for f, c in field_change_count.most_common(10)
    ]

    # Proximity to major event (drift burst = schema instability)
    drift_burst = False
    near_major_event: str | None = None
    if drift_times:
        recent_drifts = [t for t in drift_times if (now - t).total_seconds() < 7 * 86400]
        if len(recent_drifts) >= 2:
            drift_burst = True
            near_major_event = "schema_instability"
    if intervals_days and avg_interval and avg_interval < 1:
        near_major_event = near_major_event or "high_frequency_changes"

    return {
        "dataset_id": dataset_id,
        "lookback_days": lookback_days,
        "change_count": len(change_times),
        "drift_count": len(drift_times),
        "avg_interval_days": round(avg_interval, 1) if avg_interval else None,
        "last_change_at": last_change.isoformat() if last_change else None,
        "next_change_likely_within_days": round(next_change_days, 1) if next_change_days is not None else None,
        "next_change_confidence": round(next_change_confidence, 2),
        "fields_most_likely_to_change": fields_most_likely,
        "proximity_to_major_event": near_major_event,
        "drift_burst": drift_burst,
    }


def _extract_changed_fields(diff_data: dict[str, Any]) -> list[str]:
    fields: list[str] = []
    diff_type = diff_data.get("type", "json")
    if diff_type == "json":
        for c in diff_data.get("changes", []):
            path = c.get("path", "")
            if "/" in path:
                fields.append(path.rsplit("/", 1)[-1])
            else:
                fields.append(path or "root")
    else:
        for m in diff_data.get("modified", []):
            fields.extend(m.get("changes", {}).keys())
    return fields
