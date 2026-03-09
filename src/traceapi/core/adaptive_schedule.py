"""Adaptive Scheduling — auto-adjust monitoring frequency based on change patterns.

Strategies:
  - High change frequency   → shorten interval (min 10 min)
  - Stable for long time    → lengthen interval (max 24h)
  - Incident mode active    → burst mode (every 10 min)
  - Cooldown after incident → gradually return to baseline

The scheduler calls `recommend_interval()` and updates the schedule's cron_expr.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

logger = logging.getLogger(__name__)

MIN_INTERVAL_MINUTES = 10
MAX_INTERVAL_MINUTES = 1440  # 24 hours
INCIDENT_INTERVAL_MINUTES = 10
BURST_DURATION_HOURS = 24


async def recommend_interval(
    db: Any,
    dataset_id: str,
    current_interval_minutes: int,
    lookback_runs: int = 20,
) -> dict[str, Any]:
    """Analyse recent run patterns and recommend an optimal polling interval.

    Returns: {
        "current_minutes": int,
        "recommended_minutes": int,
        "reason": str,
        "change_rate": float,   # changes per run in lookback
        "incident_active": bool,
    }
    """
    from sqlalchemy import func, select
    from traceapi.store.models import Alert, Dataset, Run

    dataset = await db.get(Dataset, dataset_id)
    incident_active = False
    if dataset and dataset.description and isinstance(dataset.description, str) and dataset.description.strip().startswith("{"):
        try:
            meta = json.loads(dataset.description)
            incident_active = bool(meta.get("incident_mode"))
        except json.JSONDecodeError as e:
            logger.warning("adaptive_schedule: failed to parse dataset description: %s", e)

    if incident_active:
        return {
            "current_minutes": current_interval_minutes,
            "recommended_minutes": INCIDENT_INTERVAL_MINUTES,
            "reason": "incident_mode_active",
            "change_rate": 0.0,
            "incident_active": True,
        }

    runs_q = await db.execute(
        select(Run)
        .where(Run.dataset_id == dataset_id, Run.status == "success")
        .order_by(Run.started_at.desc())
        .limit(lookback_runs)
    )
    runs = runs_q.scalars().all()
    total_runs = len(runs)

    if total_runs < 3:
        return {
            "current_minutes": current_interval_minutes,
            "recommended_minutes": current_interval_minutes,
            "reason": "insufficient_data",
            "change_rate": 0.0,
            "incident_active": False,
        }

    run_ids = [r.id for r in runs]
    total_changes = 0
    if run_ids:
        change_q = await db.execute(
            select(func.count()).select_from(Alert)
            .where(
                Alert.dataset_id == dataset_id,
                Alert.alert_type == "change",
                Alert.run_id.in_(run_ids),
            )
        )
        total_changes = change_q.scalar() or 0

    change_rate = min(total_changes / max(total_runs, 1), 1.0)

    if change_rate > 0.5:
        recommended = max(current_interval_minutes // 2, MIN_INTERVAL_MINUTES)
        reason = "high_change_rate"
    elif change_rate > 0.2:
        recommended = current_interval_minutes
        reason = "moderate_change_rate"
    elif change_rate < 0.05 and total_runs >= 10:
        recommended = min(current_interval_minutes * 2, MAX_INTERVAL_MINUTES)
        reason = "very_stable"
    else:
        recommended = min(int(current_interval_minutes * 1.25), MAX_INTERVAL_MINUTES)
        reason = "stable"

    return {
        "current_minutes": current_interval_minutes,
        "recommended_minutes": recommended,
        "reason": reason,
        "change_rate": round(change_rate, 3),
        "incident_active": False,
    }


async def apply_adaptive_schedule(db: Any, dataset_id: str) -> dict[str, Any] | None:
    """Evaluate and apply adaptive scheduling for a dataset. Returns recommendation or None."""
    from sqlalchemy import select
    from traceapi.store.models import Schedule

    sched_q = await db.execute(
        select(Schedule).where(Schedule.dataset_id == dataset_id, Schedule.enabled == 1).limit(1)
    )
    schedule = sched_q.scalar_one_or_none()
    if not schedule:
        return None

    from traceapi.worker.scheduler import _parse_simple_cron
    current_info = _parse_simple_cron(schedule.cron_expr)
    current_minutes = current_info.get("interval_minutes", 60)

    rec = await recommend_interval(db, dataset_id, current_minutes)

    if rec["recommended_minutes"] != current_minutes:
        schedule.cron_expr = f"every {rec['recommended_minutes']}m"
        schedule.updated_at = datetime.now(timezone.utc).isoformat()

    return rec
