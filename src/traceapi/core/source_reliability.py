"""Source Reliability Scoring — compute health metrics per source/dataset.

Metrics:
  - success_rate: ratio of successful runs
  - avg_response_ms: average fetch duration
  - schema_stability: ratio of runs without schema drift
  - change_frequency: changes per run
  - overall_score: weighted composite (0.0–1.0)
  - rating: Stable / Moderate / Unstable / Unknown
"""

from __future__ import annotations

from typing import Any


async def compute_source_reliability(
    db: Any,
    dataset_id: str,
    lookback_runs: int = 50,
) -> dict[str, Any]:
    """Compute reliability metrics for a dataset's source."""
    from sqlalchemy import func, select
    from traceapi.store.models import Alert, Artifact, Run, RunStep

    runs_q = await db.execute(
        select(Run)
        .where(Run.dataset_id == dataset_id)
        .order_by(Run.started_at.desc())
        .limit(lookback_runs)
    )
    runs = runs_q.scalars().all()

    if not runs:
        return {
            "dataset_id": dataset_id,
            "total_runs": 0,
            "success_rate": 0.0,
            "avg_response_ms": 0,
            "schema_stability": 1.0,
            "change_frequency": 0.0,
            "overall_score": 0.0,
            "rating": "Unknown",
            "recent_trend": "stable",
        }

    total = len(runs)
    successes = sum(1 for r in runs if r.status == "success")
    success_rate = successes / total

    durations = []
    for run in runs:
        steps_q = await db.execute(
            select(RunStep).where(RunStep.run_id == run.id, RunStep.step_name == "fetch")
        )
        fetch_step = steps_q.scalar_one_or_none()
        if fetch_step and fetch_step.duration_ms:
            durations.append(fetch_step.duration_ms)
    avg_response_ms = int(sum(durations) / len(durations)) if durations else 0

    drift_q = await db.execute(
        select(func.count()).select_from(Alert)
        .where(Alert.dataset_id == dataset_id, Alert.alert_type == "drift")
    )
    drift_count = drift_q.scalar() or 0
    schema_stability = max(0.0, 1.0 - (drift_count / max(total, 1)))

    change_q = await db.execute(
        select(func.count()).select_from(Alert)
        .where(Alert.dataset_id == dataset_id, Alert.alert_type == "change")
    )
    change_count = change_q.scalar() or 0
    change_frequency = change_count / max(total, 1)

    overall = (success_rate * 0.4 + schema_stability * 0.3 + (1 - min(change_frequency, 1.0)) * 0.1 + (1 if avg_response_ms < 5000 else 0.5 if avg_response_ms < 15000 else 0) * 0.2)
    overall = round(min(max(overall, 0), 1.0), 2)

    recent_trend = "stable"
    if total >= 20:
        recent_n = total // 2
        recent_successes = sum(1 for r in runs[:recent_n] if r.status == "success")
        older_successes = sum(1 for r in runs[recent_n:] if r.status == "success")
        recent_rate = recent_successes / recent_n
        older_rate = older_successes / (total - recent_n)
        if recent_rate - older_rate >= 0.15:
            recent_trend = "improving"
        elif older_rate - recent_rate >= 0.15:
            recent_trend = "declining"

    if overall >= 0.85:
        rating = "Stable"
    elif overall >= 0.6:
        rating = "Moderate"
    elif overall >= 0.3:
        rating = "Unstable"
    else:
        rating = "Critical"

    return {
        "dataset_id": dataset_id,
        "total_runs": total,
        "success_rate": round(success_rate, 3),
        "avg_response_ms": avg_response_ms,
        "schema_stability": round(schema_stability, 3),
        "change_frequency": round(change_frequency, 3),
        "overall_score": overall,
        "rating": rating,
        "recent_trend": recent_trend,
    }
