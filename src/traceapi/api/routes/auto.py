"""Auto Pipeline — give a URL, get a fully configured monitoring pipeline + first proof."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from traceapi.api.deps import AuthDep, CasDep, DbDep
from traceapi.core.auto_detect import build_steps_from_detection, detect_pipeline_spec, slugify_url
from traceapi.core.hashing import canonical_json
from traceapi.core.ids import dataset_id, pipeline_id, run_id, source_id
from traceapi.engine.pipeline_spec import parse_pipeline_spec
from traceapi.engine.runner import execute_pipeline
from traceapi.store.models import (
    Artifact,
    Dataset,
    DatasetBinding,
    Pipeline,
    Proof,
    Run,
    RunStep,
    Snapshot,
    Source,
)

router = APIRouter(prefix="/v1/auto", tags=["auto"])


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class AutoRequest(BaseModel):
    url: str
    name: str | None = None
    engine: str = Field("http", pattern="^(http|playwright)$")
    schedule: str | None = Field(None, description="Cron expression for recurring monitoring")


class AutoResponse(BaseModel):
    dataset_id: str
    dataset_slug: str
    source_id: str
    pipeline_id: str
    proof_id: str
    proof_sha256: str
    proof_url: str
    detected_type: str
    sample_fields: list[str]
    data_preview: Any = None
    steps: list[dict[str, Any]]


@router.post("", status_code=status.HTTP_201_CREATED)
async def auto_pipeline(
    body: AutoRequest, db: DbDep, cas: CasDep, auth: AuthDep,
) -> AutoResponse:
    """Zero-config: give a URL, get back a dataset + pipeline + first proof.

    The system fetches the URL, auto-detects content type (JSON API, HTML table, etc.),
    builds an optimal pipeline spec, executes it, and returns the proof.
    """
    from traceapi.engine.steps.fetch_http import execute_fetch_http
    from traceapi.engine.pipeline_spec import FetchStep

    probe_step = FetchStep(type="fetch", engine=body.engine)
    probe_result = await execute_fetch_http(body.url, probe_step, cas)
    content_type = probe_result.headers.get("content-type", "")

    detection = detect_pipeline_spec(content_type, probe_result.raw_bytes, body.url)
    steps_dict = build_steps_from_detection(detection, engine=body.engine)
    spec = parse_pipeline_spec({"steps": steps_dict})

    result = await execute_pipeline(source_url=body.url, spec=spec, cas=cas)
    if result.status == "failed":
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "error_code": result.error_code,
                "error_detail": result.error_detail,
                "detected_type": detection["detected_type"],
            },
        )

    now = _now_iso()
    spec_sha256 = spec.compute_sha256()
    slug = slugify_url(body.url)
    ds_name = body.name or f"Monitor: {slug}"

    src_id = source_id()
    db.add(Source(id=src_id, type="http_url", config_json=json.dumps({"url": body.url}), created_at=now))

    pl_id = pipeline_id()
    db.add(Pipeline(
        id=pl_id, version=1, name=f"auto-{slug}",
        spec_json=canonical_json(spec.model_dump(mode="json")),
        spec_sha256=spec_sha256, created_at=now,
    ))

    ds_id = dataset_id()
    db.add(Dataset(id=ds_id, name=ds_name, slug=slug, created_at=now, updated_at=now))

    db.add(DatasetBinding(
        dataset_id=ds_id, source_id=src_id,
        pipeline_id=pl_id, pipeline_version=1,
        active=1, created_at=now,
    ))

    snap = Snapshot(
        id=result.snapshot_id, source_id=src_id, captured_at=now,
        raw_sha256=result.snapshot_raw_sha256,
        normalized_sha256=result.snapshot_normalized_sha256,
        raw_ref=result.snapshot_raw_ref,
        headers_json=result.snapshot_headers_json,
        fetch_meta_json=result.snapshot_fetch_meta_json,
    )
    db.add(snap)

    rid = run_id()
    db.add(Run(
        id=rid, dataset_id=ds_id, pipeline_id=pl_id, pipeline_version=1,
        snapshot_id=result.snapshot_id, status=result.status,
        started_at=now, finished_at=now, run_sha256=result.run_sha256,
    ))

    for sr in result.steps:
        db.add(RunStep(
            run_id=rid, idx=sr.idx, step_name=sr.step_name,
            input_sha256=sr.input_sha256, output_sha256=sr.output_sha256,
            logs_sha256=sr.logs_sha256, status=sr.status,
            started_at=sr.started_at, finished_at=sr.finished_at,
        ))

    art_list = []
    for ar in result.artifacts:
        db.add(Artifact(
            id=ar.id, run_id=rid, type=ar.type,
            sha256=ar.sha256, ref=ar.ref,
            size_bytes=ar.size_bytes, created_at=now,
        ))
        art_list.append({"type": ar.type, "sha256": ar.sha256})

    proof = Proof(
        id=result.proof_id, run_id=rid, snapshot_id=result.snapshot_id,
        proof_sha256=result.proof_sha256, visibility="private",
        evidence_level=2, created_at=now,
    )
    db.add(proof)
    await db.flush()

    if body.schedule:
        from traceapi.core.ids import _gen
        from traceapi.store.models import Schedule
        sch_id = _gen("sch")
        db.add(Schedule(
            id=sch_id, dataset_id=ds_id, cron_expr=body.schedule,
            timezone="UTC", enabled=1, created_at=now, updated_at=now,
        ))

    preview = None
    if isinstance(result.parsed_data, list):
        preview = result.parsed_data[:5]

    return AutoResponse(
        dataset_id=ds_id,
        dataset_slug=slug,
        source_id=src_id,
        pipeline_id=pl_id,
        proof_id=result.proof_id,
        proof_sha256=result.proof_sha256,
        proof_url=f"/p/{result.proof_id}",
        detected_type=detection["detected_type"],
        sample_fields=detection.get("sample_fields", []),
        data_preview=preview,
        steps=steps_dict,
    )
