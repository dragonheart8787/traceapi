"""Failure Prediction / Pre-emptive Repair — predict pipeline failure, suggest fallback.

Uses reliability + drift patterns to:
  - Predict pipeline likely to fail soon
  - Recommend fallback testing
  - Auto-suggest backup parse strategies (via self-heal)
"""

from __future__ import annotations

from typing import Any


async def predict_failure_risk(
    db: Any,
    dataset_id: str,
    lookback_runs: int = 30,
) -> dict[str, Any]:
    """Assess failure risk and recommend pre-emptive actions."""
    from traceapi.core.source_reliability import compute_source_reliability
    from traceapi.store.models import Alert, Run
    from sqlalchemy import func, select

    reliability = await compute_source_reliability(db, dataset_id)
    total_runs = reliability.get("total_runs", 0)
    success_rate = reliability.get("success_rate", 1.0)
    schema_stability = reliability.get("schema_stability", 1.0)
    recent_trend = reliability.get("recent_trend", "stable")

    drift_q = await db.execute(
        select(func.count()).select_from(Alert)
        .where(Alert.dataset_id == dataset_id, Alert.alert_type == "drift")
    )
    drift_count = drift_q.scalar() or 0

    failure_q = await db.execute(
        select(Run).where(
            Run.dataset_id == dataset_id,
            Run.status == "failed",
        ).order_by(Run.started_at.desc()).limit(5)
    )
    recent_failures = failure_q.scalars().all()

    # Risk score 0–1 (higher = more likely to fail)
    risk_score = 0.0
    risk_score += (1 - success_rate) * 0.4
    risk_score += (1 - schema_stability) * 0.3
    risk_score += (0.3 if recent_trend == "declining" else 0) 
    risk_score += min(0.2, drift_count / 20)
    risk_score = min(1.0, risk_score)

    predicted_failure_soon = risk_score >= 0.6
    recommendations: list[dict[str, Any]] = []

    if predicted_failure_soon:
        recommendations.append({
            "action": "run_self_heal_test",
            "endpoint": "POST /v1/datasets/{id}/self-heal-test",
            "reason": "Failure risk elevated; test fallback parse strategies",
        })
    if schema_stability < 0.7:
        recommendations.append({
            "action": "suggest_ignores",
            "endpoint": "GET /v1/datasets/{id}/suggest-ignores",
            "reason": "Schema instability may require ignore rules for noisy fields",
        })
    if recent_trend == "declining":
        recommendations.append({
            "action": "check_source",
            "reason": "Success rate declining; verify source availability and response format",
        })
    if recent_failures and len(recent_failures) >= 2:
        error_codes = [f.error_code or "UNKNOWN" for f in recent_failures]
        recommendations.append({
            "action": "review_errors",
            "error_codes": error_codes[:3],
            "reason": f"Recent failures: {', '.join(error_codes[:3])}",
        })

    return {
        "dataset_id": dataset_id,
        "risk_score": round(risk_score, 2),
        "predicted_failure_soon": predicted_failure_soon,
        "reliability": reliability,
        "drift_count": drift_count,
        "recent_failure_count": len(recent_failures),
        "recommendations": recommendations,
    }
