"""Autonomous system routes — adaptive scheduling, ignore suggestions, self-heal, compliance, RBAC."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import select

from traceapi.api.deps import AuthDep, CasDep, DbDep
from traceapi.store.models import Dataset, Schedule

router = APIRouter(tags=["autonomous"])


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# =============== 1. Adaptive Scheduling ===============

@router.get("/v1/datasets/{dataset_id}/schedule/recommend")
async def recommend_schedule(dataset_id: str, db: DbDep, auth: AuthDep) -> dict[str, Any]:
    """Get adaptive scheduling recommendation based on change patterns."""
    ds = await db.get(Dataset, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")
    from traceapi.core.adaptive_schedule import recommend_interval
    from traceapi.worker.scheduler import _parse_simple_cron

    sched_q = await db.execute(
        select(Schedule).where(Schedule.dataset_id == dataset_id, Schedule.enabled == 1).limit(1)
    )
    sched = sched_q.scalar_one_or_none()
    current_minutes = 60
    if sched:
        current_minutes = _parse_simple_cron(sched.cron_expr).get("interval_minutes", 60)

    return await recommend_interval(db, dataset_id, current_minutes)


@router.post("/v1/datasets/{dataset_id}/schedule/apply-adaptive")
async def apply_adaptive(dataset_id: str, db: DbDep, auth: AuthDep) -> dict[str, Any]:
    """Apply adaptive scheduling recommendation to the dataset's schedule."""
    ds = await db.get(Dataset, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")
    from traceapi.core.adaptive_schedule import apply_adaptive_schedule
    result = await apply_adaptive_schedule(db, dataset_id)
    if result is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No active schedule for this dataset")
    return result


# =============== 2. Automatic Ignore Suggestion ===============

@router.get("/v1/datasets/{dataset_id}/suggest-ignores")
async def suggest_ignores(dataset_id: str, db: DbDep, cas: CasDep, auth: AuthDep) -> dict[str, Any]:
    """Analyze recent diffs and suggest fields to add to ignore rules."""
    ds = await db.get(Dataset, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")
    from traceapi.core.ignore_suggest import suggest_ignore_rules
    return await suggest_ignore_rules(db, cas, dataset_id)


@router.post("/v1/datasets/{dataset_id}/apply-suggestions")
async def apply_suggestions(dataset_id: str, db: DbDep, cas: CasDep, auth: AuthDep) -> dict[str, Any]:
    """Auto-apply all high-confidence ignore suggestions."""
    ds = await db.get(Dataset, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")

    from traceapi.core.ignore_suggest import suggest_ignore_rules
    result = await suggest_ignore_rules(db, cas, dataset_id)

    try:
        current_rules = json.loads(ds.ignore_rules) if ds.ignore_rules else {}
    except json.JSONDecodeError:
        current_rules = {}
    current_fields = set(current_rules.get("ignore_fields", []))

    applied = []
    for s in result["suggestions"]:
        if s["confidence"] >= 0.8 and s["field"] not in current_fields:
            current_fields.add(s["field"])
            applied.append(s["field"])

    current_rules["ignore_fields"] = sorted(current_fields)
    ds.ignore_rules = json.dumps(current_rules)
    ds.updated_at = _now_iso()

    return {"applied_fields": applied, "total_ignore_fields": len(current_fields)}


# =============== 3. Self-Healing Status ===============

@router.post("/v1/datasets/{dataset_id}/self-heal-test")
async def self_heal_test(dataset_id: str, db: DbDep, cas: CasDep, auth: AuthDep) -> dict[str, Any]:
    """Test self-healing capability by fetching the source and trying recovery strategies."""
    from traceapi.store.models import DatasetBinding, Pipeline, Source
    from traceapi.core.self_heal import attempt_parse_recovery, build_heal_report
    from traceapi.engine.steps.fetch_http import execute_fetch_http
    from traceapi.engine.pipeline_spec import FetchStep, parse_pipeline_spec

    binding_q = await db.execute(select(DatasetBinding).where(DatasetBinding.dataset_id == dataset_id))
    binding = binding_q.scalar_one_or_none()
    if not binding:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No binding")

    source = await db.get(Source, binding.source_id)
    if not source:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Source not found")
    url = json.loads(source.config_json).get("url", "")

    pl_q = await db.execute(
        select(Pipeline).where(Pipeline.id == binding.pipeline_id, Pipeline.version == binding.pipeline_version)
    )
    pl = pl_q.scalar_one_or_none()
    if not pl:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pipeline not found")

    spec_data = json.loads(pl.spec_json)
    parse_step = None
    for step in spec_data.get("steps", []):
        if step.get("type") == "parse":
            parse_step = step
            break

    fetch_step = FetchStep(type="fetch", engine="http")
    fetch_result = await execute_fetch_http(url, fetch_step, cas)

    original_format = parse_step.get("format", "json") if parse_step else "json"
    original_selector = parse_step.get("selector") if parse_step else None
    original_jsonpath = parse_step.get("jsonpath") if parse_step else None

    recovery = attempt_parse_recovery(
        fetch_result.raw_bytes, original_format, original_selector, original_jsonpath
    )

    if recovery:
        report = build_heal_report(original_format, original_selector, original_jsonpath, recovery)
        return {"status": "recoverable", **report}
    return {"status": "healthy", "healed": False, "message": "Current pipeline configuration works correctly."}


# =============== 3b. Learning from User Behavior (Feedback Summary) ===============

@router.get("/v1/datasets/{dataset_id}/feedback-summary")
async def feedback_summary(dataset_id: str, db: DbDep, auth: AuthDep) -> dict[str, Any]:
    """Aggregate user feedback: what matters vs noise, by alert_type."""
    ds = await db.get(Dataset, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")

    from sqlalchemy import func
    from traceapi.store.models import Alert

    # Overall counts
    total_q = await db.execute(
        select(func.count()).select_from(Alert).where(Alert.dataset_id == dataset_id)
    )
    total = total_q.scalar() or 0

    important_q = await db.execute(
        select(func.count()).select_from(Alert)
        .where(Alert.dataset_id == dataset_id, Alert.feedback == "important")
    )
    noise_q = await db.execute(
        select(func.count()).select_from(Alert)
        .where(Alert.dataset_id == dataset_id, Alert.feedback == "noise")
    )
    acked_q = await db.execute(
        select(func.count()).select_from(Alert)
        .where(Alert.dataset_id == dataset_id, Alert.acknowledged == 1)
    )
    important_count = important_q.scalar() or 0
    noise_count = noise_q.scalar() or 0
    acked_count = acked_q.scalar() or 0

    # By alert_type
    by_type: dict[str, dict[str, int]] = {}
    for at in ("change", "drift", "failure"):
        sub = (
            select(Alert.feedback, func.count())
            .where(Alert.dataset_id == dataset_id, Alert.alert_type == at)
            .group_by(Alert.feedback)
        )
        rows = (await db.execute(sub)).all()
        by_type[at] = {"important": 0, "noise": 0, "acked": 0}
        for fb, cnt in rows:
            if fb == "important":
                by_type[at]["important"] = cnt
            elif fb == "noise":
                by_type[at]["noise"] = cnt
        ack_sub = await db.execute(
            select(func.count()).select_from(Alert)
            .where(Alert.dataset_id == dataset_id, Alert.alert_type == at, Alert.acknowledged == 1)
        )
        by_type[at]["acked"] = ack_sub.scalar() or 0

    # Learning insights: importance_score per alert_type, recommendations
    importance_score: dict[str, float] = {}
    for at, counts in by_type.items():
        imp = counts["important"]
        n = counts["noise"]
        ack = counts["acked"]
        denom = imp + n
        if denom > 0:
            importance_score[at] = round(imp / denom, 3)  # 1 = all important, 0 = all noise
        elif ack > 0:
            importance_score[at] = 0.5  # acked but no explicit feedback
        else:
            importance_score[at] = 0.0

    recommendations: list[str] = []
    if total >= 5 and noise_count > important_count * 2:
        recommendations.append("多數 alert 被標為噪音，建議提高 significance_threshold 或增設 ignore_rules")
    if importance_score.get("change", 0) >= 0.8 and importance_score.get("drift", 0) < 0.5:
        recommendations.append("使用者重視 change，drift 較少關注 — 可考慮放寬 schema_policy")
    if important_count >= 3 and total > 0:
        high_importance = [at for at, s in importance_score.items() if s >= 0.7]
        if high_importance:
            recommendations.append(f"高度重視的 alert 類型: {', '.join(high_importance)} — 建議優先通知")

    return {
        "dataset_id": dataset_id,
        "total_alerts": total,
        "important": important_count,
        "noise": noise_count,
        "acked": acked_count,
        "by_alert_type": by_type,
        "importance_score": importance_score,
        "recommendations": recommendations,
    }


# =============== 4. Compliance Mode ===============

class ComplianceEnableRequest(BaseModel):
    require_signature: bool = True


@router.get("/v1/datasets/{dataset_id}/compliance")
async def compliance_status(dataset_id: str, db: DbDep, auth: AuthDep) -> dict[str, Any]:
    from traceapi.core.compliance import check_compliance
    return await check_compliance(db, dataset_id)


@router.post("/v1/datasets/{dataset_id}/compliance/enable", status_code=status.HTTP_200_OK)
async def enable_compliance_mode(
    dataset_id: str, body: ComplianceEnableRequest, db: DbDep, auth: AuthDep,
) -> dict[str, Any]:
    from traceapi.core.access_control import require_scope
    require_scope(auth, "admin:compliance")
    from traceapi.core.compliance import enable_compliance
    result = await enable_compliance(db, dataset_id, body.require_signature)
    if "error" in result:
        raise HTTPException(status.HTTP_404_NOT_FOUND, result["error"])
    return result


@router.get("/v1/datasets/{dataset_id}/audit-trail")
async def audit_trail(dataset_id: str, db: DbDep, auth: AuthDep) -> dict[str, Any]:
    from traceapi.core.compliance import check_compliance
    c = await check_compliance(db, dataset_id)
    return {"dataset_id": dataset_id, "compliance_enabled": c["enabled"], "trail": c.get("audit_trail", [])}


# =============== 4b. Legal Hold Mode ===============

class LegalHoldRequest(BaseModel):
    enabled: bool
    reason: str | None = None


@router.get("/v1/datasets/{dataset_id}/legal-hold")
async def legal_hold_status(dataset_id: str, db: DbDep, auth: AuthDep) -> dict[str, Any]:
    """Get legal hold status. When enabled, all data modifications and GC are frozen."""
    from traceapi.core.compliance import check_compliance
    c = await check_compliance(db, dataset_id)
    return {
        "dataset_id": dataset_id,
        "legal_hold": c.get("legal_hold", False),
        "legal_hold_reason": c.get("legal_hold_reason"),
        "legal_hold_at": c.get("legal_hold_at"),
    }


@router.post("/v1/datasets/{dataset_id}/legal-hold", status_code=status.HTTP_200_OK)
async def set_legal_hold(
    dataset_id: str, body: LegalHoldRequest, db: DbDep, auth: AuthDep,
) -> dict[str, Any]:
    """Enable or disable legal hold. Requires admin:compliance scope."""
    from traceapi.core.access_control import require_scope
    require_scope(auth, "admin:compliance")
    from traceapi.core.compliance import set_legal_hold as _set_legal_hold
    result = await _set_legal_hold(db, dataset_id, body.enabled, body.reason)
    if "error" in result:
        raise HTTPException(status.HTTP_404_NOT_FOUND, result["error"])
    return result


# =============== 5. Access Control ===============

@router.get("/v1/auth/whoami")
async def whoami(auth: AuthDep) -> dict[str, Any]:
    """Show current authentication status and role."""
    from traceapi.core.access_control import get_role, get_scopes
    role = get_role(auth)
    scopes = sorted(get_scopes(auth))
    return {
        "authenticated": auth is not None,
        "key_id": auth.id if auth else None,
        "key_name": auth.name if auth else None,
        "role": role,
        "scopes": scopes,
    }


@router.get("/v1/auth/roles")
async def list_roles() -> dict[str, Any]:
    """List available roles and their scopes."""
    from traceapi.core.access_control import ROLE_SCOPES
    return {"roles": ROLE_SCOPES}
