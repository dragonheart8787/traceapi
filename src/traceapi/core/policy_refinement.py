"""Automatic Policy Refinement — rule-based suggestions from reliability, stability, noise."""

from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)


def _safe_ignore_rules(ds: Any) -> dict:
    if not getattr(ds, "ignore_rules", None):
        return {}
    try:
        return json.loads(ds.ignore_rules)
    except json.JSONDecodeError as e:
        logger.warning("policy_refinement: invalid ignore_rules JSON: %s", e)
        return {}


async def get_policy_suggestions(db: Any, dataset_id: str) -> dict[str, Any]:
    """Produce policy suggestions from reliability, change frequency, critical ratio, noise."""
    from traceapi.core.source_reliability import compute_source_reliability
    from traceapi.core.incident import get_incident_status
    from traceapi.store.models import Alert, Dataset
    from sqlalchemy import func, select

    ds = await db.get(Dataset, dataset_id)
    if not ds:
        return {"error": "dataset_not_found"}

    reliability = await compute_source_reliability(db, dataset_id)
    incident = get_incident_status(ds)
    rules = _safe_ignore_rules(ds)

    suggestions: list[dict[str, Any]] = []

    # Long-term stable → suggest lower evidence requirement or reduce polling
    total_runs = reliability.get("total_runs", 0)
    overall_score = reliability.get("overall_score", 0.0)
    change_freq = reliability.get("change_frequency", 0.0)

    if total_runs >= 30 and overall_score >= 0.85 and change_freq < 0.2:
        suggestions.append({
            "id": "reduce_evidence",
            "type": "stability",
            "title": "長期穩定 — 可考慮降低證據門檻",
            "detail": "此 dataset 長期穩定、變更頻率低，可降低 evidence level 以減少儲存成本。",
            "confidence": 0.8,
            "action": "考慮將 evidence_level 降至 1",
        })
        suggestions.append({
            "id": "reduce_polling",
            "type": "stability",
            "title": "長期穩定 — 可放寬排程間隔",
            "detail": "變更頻率低，可延長 polling 間隔以節省資源。",
            "confidence": 0.75,
            "action": "使用 /schedule/recommend 取得建議",
        })

    # High critical ratio → suggest compliance mode
    critical_q = await db.execute(
        select(func.count()).select_from(Alert)
        .where(Alert.dataset_id == dataset_id, Alert.severity == "critical")
    )
    total_alert_q = await db.execute(
        select(func.count()).select_from(Alert).where(Alert.dataset_id == dataset_id)
    )
    critical_count = critical_q.scalar() or 0
    total_alerts = total_alert_q.scalar() or 1
    critical_ratio = critical_count / total_alerts

    if critical_ratio >= 0.2 and critical_count >= 3:
        suggestions.append({
            "id": "enable_compliance",
            "type": "critical",
            "title": "Critical 比例高 — 建議啟用 Compliance Mode",
            "detail": f"此 dataset 有 {critical_count} 筆 critical alert，建議啟用以維護稽核軌跡。",
            "confidence": 0.85,
            "action": "POST /v1/datasets/{id}/compliance/enable",
        })

    # High noise (many marked noise or many ignore suggestions) → suggest more ignore rules
    noise_q = await db.execute(
        select(func.count()).select_from(Alert)
        .where(Alert.dataset_id == dataset_id, Alert.feedback == "noise")
    )
    noise_count = noise_q.scalar() or 0
    ignore_fields = rules.get("ignore_fields", [])
    if noise_count >= 3 or (noise_count >= 1 and len(ignore_fields) < 5):
        suggestions.append({
            "id": "add_ignore_rules",
            "type": "noise",
            "title": "噪音偏高 — 建議增設 ignore rules",
            "detail": f"有 {noise_count} 筆被標為 noise，或可使用 /suggest-ignores 取得建議。",
            "confidence": 0.8,
            "action": "GET /v1/datasets/{id}/suggest-ignores",
        })

    # Low reliability → suggest check pipeline
    if reliability.get("rating") in ("Unstable", "Critical") or overall_score < 0.5:
        suggestions.append({
            "id": "check_pipeline",
            "type": "reliability",
            "title": "穩定度偏低 — 建議檢查 pipeline",
            "detail": f"評級: {reliability.get('rating')}，success_rate: {reliability.get('success_rate')}。",
            "confidence": 0.9,
            "action": "POST /v1/datasets/{id}/self-heal-test",
        })

    # Incident mode active → suggest resolve
    if incident.get("incident_mode"):
        suggestions.append({
            "id": "resolve_incident",
            "type": "incident",
            "title": "Incident 進行中 — 建議處理後解除",
            "detail": "請確認問題已排除後，使用 incident/resolve 解除 incident mode。",
            "confidence": 0.95,
            "action": "POST /v1/datasets/{id}/incident/resolve",
        })

    # High ack rate, few important → user may care about few things
    important_q = await db.execute(
        select(func.count()).select_from(Alert)
        .where(Alert.dataset_id == dataset_id, Alert.feedback == "important")
    )
    important_count = important_q.scalar() or 0
    if important_count >= 2 and noise_count >= important_count:
        suggestions.append({
            "id": "refine_alerts",
            "type": "behavior",
            "title": "從行為學習 — 可優化 alert 門檻",
            "detail": f"使用者已標記 {important_count} 重要、{noise_count} 噪音，可調整 significance_threshold 降低假陽性。",
            "confidence": 0.7,
            "action": "調整 ignore_rules.significance_threshold",
        })

    # Schema drift frequent → suggest schema_policy
    schema_stability = reliability.get("schema_stability", 1.0)
    if schema_stability < 0.7 and total_runs >= 10:
        suggestions.append({
            "id": "schema_policy",
            "type": "schema",
            "title": "Schema 不穩定 — 建議審視 schema_policy",
            "detail": f"schema_stability: {schema_stability}，可考慮 strict 或 auto_migrate。",
            "confidence": 0.75,
            "action": "PATCH dataset schema_policy",
        })

    # Sort by confidence descending
    suggestions.sort(key=lambda s: s.get("confidence", 0), reverse=True)

    return {
        "dataset_id": dataset_id,
        "reliability": reliability,
        "incident_mode": incident.get("incident_mode", False),
        "suggestions": suggestions,
    }
