"""Advanced routes — ignore rules, source reliability, incident mode, bulk import, templates, lineage, redaction."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from traceapi.api.deps import AuthDep, CasDep, DbDep
from traceapi.store.models import Dataset, Proof, Run

router = APIRouter(tags=["advanced"])


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# =============== 1. Ignore Rules (False Positive Control) ===============

class IgnoreRulesBody(BaseModel):
    ignore_fields: list[str] = Field(default_factory=list)
    ignore_regex: list[str] = Field(default_factory=list)
    ignore_selectors: list[str] = Field(default_factory=list)
    significance_threshold: float = Field(0.0, ge=0.0, le=1.0)


@router.get("/v1/datasets/{dataset_id}/ignore-rules")
async def get_ignore_rules(dataset_id: str, db: DbDep, auth: AuthDep) -> dict[str, Any]:
    ds = await db.get(Dataset, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")
    rules = json.loads(ds.ignore_rules) if ds.ignore_rules else {}
    return {"dataset_id": dataset_id, **rules}


@router.put("/v1/datasets/{dataset_id}/ignore-rules")
async def set_ignore_rules(dataset_id: str, body: IgnoreRulesBody, db: DbDep, auth: AuthDep) -> dict[str, Any]:
    ds = await db.get(Dataset, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")
    ds.ignore_rules = json.dumps(body.model_dump())
    ds.updated_at = _now_iso()
    return {"dataset_id": dataset_id, "status": "updated", **body.model_dump()}


# =============== 2. Source Reliability ===============

@router.get("/v1/datasets/{dataset_id}/reliability")
async def source_reliability(dataset_id: str, db: DbDep, auth: AuthDep) -> dict[str, Any]:
    ds = await db.get(Dataset, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")
    from traceapi.core.source_reliability import compute_source_reliability
    return await compute_source_reliability(db, dataset_id)


# =============== 2a. Long-Term Trend Analytics ===============

@router.get("/v1/datasets/{dataset_id}/trends")
async def dataset_trends(
    dataset_id: str,
    db: DbDep, auth: AuthDep,
    bucket: str = Query("day", description="Aggregation: day | week"),
    days: int = Query(90, ge=7, le=365),
) -> dict[str, Any]:
    """Trend analytics: change frequency over time, stability curve, anomaly spikes."""
    ds = await db.get(Dataset, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")
    if bucket not in ("day", "week"):
        bucket = "day"
    from traceapi.core.trend_analytics import get_trends
    return await get_trends(db, dataset_id, bucket=bucket, days=days)


# =============== 2b. Predictive Change Modeling ===============

@router.get("/v1/datasets/{dataset_id}/predict-changes")
async def predict_changes(
    dataset_id: str,
    db: DbDep, cas: CasDep, auth: AuthDep,
    lookback_days: int = Query(90, ge=14, le=365),
) -> dict[str, Any]:
    """Predict when/which fields will change, proximity to major events."""
    ds = await db.get(Dataset, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")
    from traceapi.core.predictive_change import predict_changes as _predict
    return await _predict(db, cas, dataset_id, lookback_days=lookback_days)


# =============== 2c. Failure Prediction ===============

@router.get("/v1/datasets/{dataset_id}/failure-risk")
async def failure_risk(
    dataset_id: str,
    db: DbDep, auth: AuthDep,
    lookback_runs: int = Query(30, ge=5, le=100),
) -> dict[str, Any]:
    """Predict pipeline failure risk and recommend pre-emptive actions."""
    ds = await db.get(Dataset, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")
    from traceapi.core.failure_prediction import predict_failure_risk
    return await predict_failure_risk(db, dataset_id, lookback_runs=lookback_runs)


# =============== 2d. Adaptive Resources ===============

@router.get("/v1/datasets/{dataset_id}/resource-hints")
async def resource_hints(dataset_id: str, db: DbDep, auth: AuthDep) -> dict[str, Any]:
    """Recommended timeout/concurrency for this dataset's source."""
    ds = await db.get(Dataset, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")
    from traceapi.core.adaptive_resources import get_adaptive_resource_hints
    return await get_adaptive_resource_hints(db, dataset_id)


# =============== 2e. Automatic Policy Refinement ===============

@router.get("/v1/datasets/{dataset_id}/policy-suggestions")
async def policy_suggestions(dataset_id: str, db: DbDep, auth: AuthDep) -> dict[str, Any]:
    """Rule-based policy suggestions: stability, critical ratio, noise, reliability."""
    ds = await db.get(Dataset, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")
    from traceapi.core.policy_refinement import get_policy_suggestions
    return await get_policy_suggestions(db, dataset_id)


# =============== 3. Incident Mode ===============

@router.get("/v1/datasets/{dataset_id}/incident")
async def incident_status(dataset_id: str, db: DbDep, auth: AuthDep) -> dict[str, Any]:
    ds = await db.get(Dataset, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")
    from traceapi.core.incident import get_incident_status
    return get_incident_status(ds)


@router.post("/v1/datasets/{dataset_id}/incident/resolve")
async def resolve_incident(dataset_id: str, db: DbDep, auth: AuthDep) -> dict[str, str]:
    from traceapi.core.incident import resolve_incident as _resolve
    resolved = await _resolve(db, dataset_id)
    if not resolved:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found or not in incident mode")
    return {"status": "resolved"}


# =============== 4. Bulk Import ===============

class BulkMonitorRequest(BaseModel):
    urls: list[str] = Field(..., min_length=1, max_length=100)
    engine: str = "http"
    schedule: str | None = None


class BulkMonitorResult(BaseModel):
    total: int
    succeeded: int
    failed: int
    results: list[dict[str, Any]]


@router.post("/v1/bulk/monitor", status_code=status.HTTP_201_CREATED)
async def bulk_monitor(body: BulkMonitorRequest, db: DbDep, cas: CasDep, auth: AuthDep) -> BulkMonitorResult:
    """Batch-create monitoring for multiple URLs at once."""
    from traceapi.core.auto_detect import build_steps_from_detection, detect_pipeline_spec, slugify_url
    from traceapi.core.hashing import canonical_json
    from traceapi.core.ids import dataset_id as gen_ds_id, pipeline_id as gen_pl_id, run_id as gen_run_id, source_id as gen_src_id
    from traceapi.engine.pipeline_spec import parse_pipeline_spec, FetchStep
    from traceapi.engine.runner import execute_pipeline
    from traceapi.engine.steps.fetch_http import execute_fetch_http
    from traceapi.store.models import (
        Artifact, DatasetBinding, Pipeline, Run, RunStep, Snapshot, Source,
    )

    results = []
    succeeded = 0
    for url in body.urls:
        try:
            probe_step = FetchStep(type="fetch", engine=body.engine)
            probe = await execute_fetch_http(url, probe_step, cas)
            ct = probe.headers.get("content-type", "")
            det = detect_pipeline_spec(ct, probe.raw_bytes, url)
            steps_dict = build_steps_from_detection(det, engine=body.engine)
            spec = parse_pipeline_spec({"steps": steps_dict})
            result = await execute_pipeline(source_url=url, spec=spec, cas=cas)

            if result.status == "failed":
                results.append({"url": url, "status": "failed", "error": result.error_detail})
                continue

            now = _now_iso()
            slug = slugify_url(url)
            src_id = gen_src_id()
            db.add(Source(id=src_id, type="http_url", config_json=json.dumps({"url": url}), created_at=now))
            pl_id = gen_pl_id()
            spec_sha = spec.compute_sha256()
            db.add(Pipeline(id=pl_id, version=1, name=f"auto-{slug}", spec_json=canonical_json(spec.model_dump(mode="json")), spec_sha256=spec_sha, created_at=now))
            ds_id = gen_ds_id()
            db.add(Dataset(id=ds_id, name=f"Monitor: {slug}", slug=slug, created_at=now, updated_at=now))
            db.add(DatasetBinding(dataset_id=ds_id, source_id=src_id, pipeline_id=pl_id, pipeline_version=1, active=1, created_at=now))
            db.add(Snapshot(id=result.snapshot_id, source_id=src_id, captured_at=now, raw_sha256=result.snapshot_raw_sha256, normalized_sha256=result.snapshot_normalized_sha256, raw_ref=result.snapshot_raw_ref, headers_json=result.snapshot_headers_json, fetch_meta_json=result.snapshot_fetch_meta_json))
            rid = gen_run_id()
            db.add(Run(id=rid, dataset_id=ds_id, pipeline_id=pl_id, pipeline_version=1, snapshot_id=result.snapshot_id, status=result.status, started_at=now, finished_at=now, run_sha256=result.run_sha256))
            for sr in result.steps:
                db.add(RunStep(run_id=rid, idx=sr.idx, step_name=sr.step_name, input_sha256=sr.input_sha256, output_sha256=sr.output_sha256, logs_sha256=sr.logs_sha256, status=sr.status, started_at=sr.started_at, finished_at=sr.finished_at))
            for ar in result.artifacts:
                db.add(Artifact(id=ar.id, run_id=rid, type=ar.type, sha256=ar.sha256, ref=ar.ref, size_bytes=ar.size_bytes, created_at=now))
            proof = Proof(id=result.proof_id, run_id=rid, snapshot_id=result.snapshot_id, proof_sha256=result.proof_sha256, visibility="private", evidence_level=2, created_at=now)
            db.add(proof)

            if body.schedule:
                from traceapi.core.ids import _gen
                from traceapi.store.models import Schedule
                db.add(Schedule(id=_gen("sch"), dataset_id=ds_id, cron_expr=body.schedule, timezone="UTC", enabled=1, created_at=now, updated_at=now))

            succeeded += 1
            results.append({"url": url, "status": "ok", "dataset_id": ds_id, "dataset_slug": slug, "proof_id": result.proof_id, "detected_type": det["detected_type"]})
        except Exception as exc:
            results.append({"url": url, "status": "error", "error": str(exc)})

    await db.flush()
    return BulkMonitorResult(total=len(body.urls), succeeded=succeeded, failed=len(body.urls) - succeeded, results=results)


# =============== 5. Onboarding Templates ===============

TEMPLATES: dict[str, dict[str, Any]] = {
    "github-releases": {
        "name": "GitHub Releases",
        "description": "Monitor latest releases for a GitHub repository",
        "url_template": "https://api.github.com/repos/{owner}/{repo}/releases",
        "parse": "json",
        "row_key": ["id"],
        "schedule": "0 */6 * * *",
    },
    "product-prices": {
        "name": "Product Price Monitor",
        "description": "Monitor price changes on an e-commerce page (HTML table)",
        "url_template": "{url}",
        "parse": "html_table",
        "selector": "table",
        "schedule": "0 */2 * * *",
    },
    "json-api": {
        "name": "JSON API Monitor",
        "description": "General-purpose JSON API monitoring with diff tracking",
        "url_template": "{url}",
        "parse": "json",
        "schedule": "0 * * * *",
    },
    "government-notices": {
        "name": "Government Notices",
        "description": "Track changes to public notices and announcements",
        "url_template": "{url}",
        "parse": "html_table",
        "schedule": "0 8 * * *",
    },
    "api-health": {
        "name": "API Health / SLA Monitor",
        "description": "Monitor API response structure and uptime for SLA compliance",
        "url_template": "{url}",
        "parse": "json",
        "schedule": "*/15 * * * *",
    },
}


@router.get("/v1/templates")
async def list_templates() -> dict[str, Any]:
    return {"templates": TEMPLATES}


@router.post("/v1/templates/{template_id}/apply", status_code=status.HTTP_201_CREATED)
async def apply_template(
    template_id: str,
    db: DbDep, cas: CasDep, auth: AuthDep,
    url: str = Query(...),
    owner: str = Query(""),
    repo: str = Query(""),
) -> dict[str, Any]:
    """Apply a monitoring template to a URL."""
    if template_id not in TEMPLATES:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Template '{template_id}' not found")

    tmpl = TEMPLATES[template_id]
    target_url = tmpl["url_template"].format(url=url, owner=owner, repo=repo)

    from traceapi.api.routes.auto import auto_pipeline, AutoRequest
    req = AutoRequest(url=target_url, schedule=tmpl.get("schedule"))
    result = await auto_pipeline(req, db, cas, auth)
    return {"template": template_id, **result.model_dump()}


# =============== 6. Proof Lineage Graph ===============

@router.get("/v1/proofs/{proof_id}/lineage")
async def proof_lineage(proof_id: str, db: DbDep, auth: AuthDep) -> dict[str, Any]:
    """Build the proof lineage graph — parent chain + replays + endorsements."""
    proof = await db.get(Proof, proof_id)
    if not proof:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Proof not found")

    run = await db.get(Run, proof.run_id)
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    nodes.append({
        "id": proof.id, "type": "proof",
        "proof_sha256": proof.proof_sha256,
        "created_at": proof.created_at,
        "evidence_level": proof.evidence_level,
    })

    # Parent chain (replays)
    if run and run.parent_proof_id:
        parent = await db.get(Proof, run.parent_proof_id)
        if parent:
            nodes.append({
                "id": parent.id, "type": "proof",
                "proof_sha256": parent.proof_sha256,
                "created_at": parent.created_at,
                "evidence_level": parent.evidence_level,
            })
            edges.append({"from": parent.id, "to": proof.id, "type": "replay"})

    # Child replays
    replay_q = await db.execute(select(Run).where(Run.parent_proof_id == proof_id))
    for child_run in replay_q.scalars().all():
        child_proof_q = await db.execute(select(Proof).where(Proof.run_id == child_run.id))
        child_proof = child_proof_q.scalar_one_or_none()
        if child_proof:
            nodes.append({
                "id": child_proof.id, "type": "proof",
                "proof_sha256": child_proof.proof_sha256,
                "created_at": child_proof.created_at,
                "evidence_level": child_proof.evidence_level,
            })
            edges.append({"from": proof.id, "to": child_proof.id, "type": "replay"})

    # Same dataset lineage (previous/next proofs)
    if run:
        sibling_q = await db.execute(
            select(Proof).join(Run, Proof.run_id == Run.id)
            .where(Run.dataset_id == run.dataset_id, Proof.id != proof_id)
            .order_by(Proof.created_at.desc())
            .limit(5)
        )
        for sib in sibling_q.scalars().all():
            if not any(n["id"] == sib.id for n in nodes):
                nodes.append({
                    "id": sib.id, "type": "proof",
                    "proof_sha256": sib.proof_sha256,
                    "created_at": sib.created_at,
                    "evidence_level": sib.evidence_level,
                })
            edge_type = "next" if sib.created_at > proof.created_at else "previous"
            edges.append({"from": proof.id, "to": sib.id, "type": edge_type})

    # Endorsements
    from traceapi.store.models import Endorsement
    end_q = await db.execute(select(Endorsement).where(Endorsement.proof_id == proof_id))
    for end in end_q.scalars().all():
        nodes.append({"id": end.id, "type": "endorsement", "endorser_name": end.endorser_name, "created_at": end.created_at})
        edges.append({"from": end.id, "to": proof.id, "type": "endorses"})

    return {
        "proof_id": proof_id,
        "nodes": nodes,
        "edges": edges,
    }


# =============== 6b. Cross-Dataset Correlation ===============

@router.get("/v1/analytics/cross-dataset")
async def cross_dataset_correlation(
    db: DbDep, cas: CasDep, auth: AuthDep,
    dataset_ids: str | None = Query(None, description="Comma-separated dataset IDs, or all if omitted"),
) -> dict[str, Any]:
    """Find datasets monitoring same source, compare consistency, find outliers."""
    ids = [x.strip() for x in dataset_ids.split(",") if x.strip()] if dataset_ids else None
    from traceapi.core.cross_dataset import correlate_datasets
    return await correlate_datasets(db, cas, dataset_ids=ids)


# =============== 6c. Reputation Rankings ===============

@router.get("/v1/reputation/rankings")
async def reputation_rankings(
    db: DbDep, auth: AuthDep,
    limit: int = Query(20, ge=1, le=100),
) -> dict[str, Any]:
    """Global reputation ranking by endorsement count and trust score."""
    from traceapi.core.reputation import list_reputation_rankings
    return await list_reputation_rankings(db, limit=limit)


@router.get("/v1/reputation/{endorser_key}")
async def endorser_reputation(endorser_key: str, db: DbDep, auth: AuthDep) -> dict[str, Any]:
    """Reputation for a specific endorser."""
    from traceapi.core.reputation import get_endorser_reputation
    return await get_endorser_reputation(db, endorser_key)


# =============== 6d. Semantic Impact Analysis ===============

@router.post("/v1/analytics/semantic-impact")
async def semantic_impact_preview(body: dict[str, Any], auth: AuthDep) -> dict[str, Any]:
    """Analyze text diff for stricter/looser, regulatory impact, risk index."""
    from traceapi.core.semantic_impact import analyze_diff_for_semantic_impact
    diff_data = body.get("diff", body)
    return analyze_diff_for_semantic_impact(diff_data)


# =============== 7. Redaction Preview ===============

@router.post("/v1/redact/preview")
async def redact_preview(body: dict[str, Any], auth: AuthDep) -> dict[str, Any]:
    """Preview redaction on arbitrary data without persisting."""
    from traceapi.core.redaction import redact_rows
    data = body.get("data", [])
    if not isinstance(data, list):
        data = [data]
    redacted, stats = redact_rows(data)
    return {"redacted": redacted, "stats": stats}
