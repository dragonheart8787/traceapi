"""B2: Change Clustering — group related alerts into incidents by dataset/source/time."""

from __future__ import annotations

from datetime import datetime, timezone, timedelta
from typing import Any

TIME_WINDOW_MINUTES = 30


async def cluster_alerts(
    db: Any,
    dataset_id: str,
    time_window_minutes: int = TIME_WINDOW_MINUTES,
) -> list[dict[str, Any]]:
    """Group unacknowledged alerts within time window into incident clusters."""
    from sqlalchemy import select
    from traceapi.store.models import Alert

    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=time_window_minutes)).isoformat()
    r = await db.execute(
        select(Alert).where(
            Alert.dataset_id == dataset_id,
            Alert.acknowledged == 0,
            Alert.created_at >= cutoff,
        )
        .order_by(Alert.created_at.asc())
    )
    alerts = r.scalars().all()
    if not alerts:
        return []

    clusters: list[dict[str, Any]] = []
    current: list[dict] = []
    last_at: str | None = None

    for a in alerts:
        t = a.created_at
        if last_at and _minutes_apart(last_at, t) > time_window_minutes:
            if current:
                clusters.append(_make_cluster(dataset_id, current))
            current = []
        current.append({
            "id": a.id,
            "alert_type": a.alert_type,
            "severity": a.severity,
            "title": a.title,
            "run_id": a.run_id,
            "proof_id": a.proof_id,
            "created_at": t,
        })
        last_at = t

    if current:
        clusters.append(_make_cluster(dataset_id, current))
    return clusters


def _minutes_apart(a: str, b: str) -> float:
    try:
        ta = datetime.fromisoformat(a.replace("Z", "+00:00"))
        tb = datetime.fromisoformat(b.replace("Z", "+00:00"))
        return abs((tb - ta).total_seconds()) / 60
    except Exception:
        return float("inf")


def _make_cluster(dataset_id: str, alerts: list[dict]) -> dict[str, Any]:
    severities = [x["severity"] for x in alerts]
    return {
        "dataset_id": dataset_id,
        "cluster_id": f"cluster_{alerts[0]['id'][:8]}_{alerts[-1]['id'][:8]}",
        "alert_count": len(alerts),
        "severity": "critical" if "critical" in severities else "warning" if "warning" in severities else "info",
        "first_at": alerts[0]["created_at"],
        "last_at": alerts[-1]["created_at"],
        "alerts": alerts,
    }
