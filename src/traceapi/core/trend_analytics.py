"""Long-Term Trend Analytics — change frequency, stability curve, anomaly spikes."""

from __future__ import annotations

from collections import defaultdict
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


def _date_key(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d")


def _week_key(dt: datetime) -> str:
    # ISO 8601 week (Mon-Sun)
    iso = dt.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


async def get_trends(
    db: Any,
    dataset_id: str,
    bucket: str = "day",
    days: int = 90,
) -> dict[str, Any]:
    """Aggregate proofs/runs for change frequency, stability curve, anomaly spikes."""
    from sqlalchemy import func, select
    from traceapi.store.models import Alert, Proof, Run

    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    cutoff_str = cutoff.isoformat()

    # Runs: success/fail over time
    runs_q = await db.execute(
        select(Run)
        .where(Run.dataset_id == dataset_id, Run.started_at >= cutoff_str)
        .order_by(Run.started_at.asc())
    )
    runs = runs_q.scalars().all()

    # Alerts: change/drift/failure counts by time
    alerts_q = await db.execute(
        select(Alert.alert_type, Alert.severity, Alert.created_at)
        .where(Alert.dataset_id == dataset_id, Alert.created_at >= cutoff_str)
    )
    alerts = alerts_q.all()

    # Bucket by day or week
    change_by_bucket: dict[str, int] = defaultdict(int)
    drift_by_bucket: dict[str, int] = defaultdict(int)
    failure_by_bucket: dict[str, int] = defaultdict(int)
    success_by_bucket: dict[str, int] = defaultdict(int)
    total_by_bucket: dict[str, int] = defaultdict(int)

    def get_bucket(s: str) -> str:
        dt = _parse_iso(s)
        if not dt:
            return ""
        return _date_key(dt) if bucket == "day" else _week_key(dt)

    for run in runs:
        bk = get_bucket(run.started_at)
        if not bk:
            continue
        total_by_bucket[bk] += 1
        if run.status == "success":
            success_by_bucket[bk] += 1
        else:
            failure_by_bucket[bk] += 1

    for at, sev, created in alerts:
        bk = get_bucket(created)
        if not bk:
            continue
        if at == "change":
            change_by_bucket[bk] += 1
        elif at == "drift":
            drift_by_bucket[bk] += 1
        elif at == "failure":
            failure_by_bucket[bk] += 1

    # Build time series
    buckets_sorted = sorted(set(total_by_bucket.keys()) | set(change_by_bucket.keys()))
    change_frequency_curve: list[dict[str, Any]] = []
    stability_curve: list[dict[str, Any]] = []
    for bk in buckets_sorted:
        total = total_by_bucket.get(bk, 0)
        success = success_by_bucket.get(bk, 0)
        changes = change_by_bucket.get(bk, 0)
        drift = drift_by_bucket.get(bk, 0)
        fail = failure_by_bucket.get(bk, 0)

        change_frequency_curve.append({
            "bucket": bk,
            "changes": changes,
            "runs": total,
            "changes_per_run": round(changes / total, 3) if total else 0,
        })
        stability_curve.append({
            "bucket": bk,
            "success_rate": round(success / total, 3) if total else 1.0,
            "total": total,
            "failures": fail,
            "drifts": drift,
        })

    # Anomaly spikes: IQR-based for change rate (more robust than mean+2std), plus low stability
    anomaly_spikes: list[dict[str, Any]] = []
    cpr_values = [c["changes_per_run"] for c in change_frequency_curve if c["runs"] > 0]
    if len(cpr_values) >= 3:
        sorted_cpr = sorted(cpr_values)
        q1_idx = max(0, len(sorted_cpr) // 4 - 1)
        q3_idx = min(len(sorted_cpr) - 1, (3 * len(sorted_cpr)) // 4)
        q1, q3 = sorted_cpr[q1_idx], sorted_cpr[q3_idx]
        iqr = max(0.001, q3 - q1)
        threshold = q3 + 1.5 * iqr
        for c in change_frequency_curve:
            if c["runs"] > 0 and c["changes_per_run"] >= threshold:
                anomaly_spikes.append({
                    "bucket": c["bucket"],
                    "type": "high_change_rate",
                    "changes_per_run": round(c["changes_per_run"], 3),
                    "changes": c["changes"],
                    "severity": "high" if c["changes_per_run"] >= q3 + 3 * iqr else "medium",
                })
    elif len(cpr_values) == 1 or len(cpr_values) == 2:
        avg_cpr = sum(cpr_values) / len(cpr_values)
        for c in change_frequency_curve:
            if c["runs"] > 0 and c["changes_per_run"] >= avg_cpr * 3:
                anomaly_spikes.append({
                    "bucket": c["bucket"],
                    "type": "high_change_rate",
                    "changes_per_run": round(c["changes_per_run"], 3),
                    "changes": c["changes"],
                    "severity": "medium",
                })
    for s in stability_curve:
        if s["total"] >= 2 and s["success_rate"] < 0.5:
            anomaly_spikes.append({
                "bucket": s["bucket"],
                "type": "low_stability",
                "success_rate": s["success_rate"],
                "failures": s["failures"],
                "severity": "high" if s["success_rate"] < 0.2 else "medium",
            })

    n_cpr = len(change_frequency_curve)
    avg_cpr = sum(c["changes_per_run"] for c in change_frequency_curve) / n_cpr if n_cpr else 0

    return {
        "dataset_id": dataset_id,
        "bucket": bucket,
        "days": days,
        "change_frequency_curve": change_frequency_curve,
        "stability_curve": stability_curve,
        "anomaly_spikes": anomaly_spikes,
        "summary": {
            "total_runs": len(runs),
            "total_alerts": len(alerts),
            "avg_changes_per_run": round(avg_cpr, 3),
            "anomaly_count": len(anomaly_spikes),
            "overall_stability": round(
                sum(s["success_rate"] for s in stability_curve) / len(stability_curve), 3
            ) if stability_curve else 1.0,
        },
    }
