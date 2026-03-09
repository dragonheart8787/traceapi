"""Quick Run API — zero-setup entry points for immediate use."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from traceapi.api.deps import AuthDep, CasDep, DbDep
from traceapi.core.cas import CAS
from traceapi.core.hashing import canonical_json, sha256_str
from traceapi.core.ids import dataset_id, pipeline_id, run_id, source_id
from traceapi.engine.pipeline_spec import PipelineSpec, parse_pipeline_spec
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

router = APIRouter(prefix="/v1/quick", tags=["quick"])


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class QuickRunRequest(BaseModel):
    url: str
    parse: str = Field("json", pattern="^(json|html_table|raw)$")
    selector: str | None = None
    jsonpath: str | None = None
    row_key: list[str] = Field(default_factory=list)
    output_formats: list[str] = Field(default_factory=lambda: ["json"])
    engine: str = Field("http", pattern="^(http|playwright)$")
    normalize: dict[str, Any] = Field(default_factory=dict)
    diff_enabled: bool = False
    diff_mode: str = "json"


class QuickRunResponse(BaseModel):
    data: Any
    proof_id: str
    proof_sha256: str
    proof_url: str
    run_id: str
    run_sha256: str
    snapshot_sha256: str
    pipeline_spec_sha256: str
    artifacts: list[dict[str, Any]] = []


class QuickDiffRequest(BaseModel):
    url: str
    parse: str = "json"
    selector: str | None = None
    jsonpath: str | None = None
    row_key: list[str] = Field(default_factory=list)
    previous_data: Any = None
    diff_mode: str = "json"
    engine: str = "http"


class QuickDiffResponse(BaseModel):
    data: Any
    diff: Any
    proof_id: str
    proof_sha256: str


class QuickProofRequest(BaseModel):
    data: Any
    source_description: str = "user_input"


class QuickProofResponse(BaseModel):
    proof_id: str
    proof_sha256: str
    proof_url: str
    artifact_sha256: str


@router.post("/run")
async def quick_run(
    body: QuickRunRequest, db: DbDep, cas: CasDep, auth: AuthDep
) -> QuickRunResponse:
    """One-shot run: fetch + parse + output + proof — no dataset/source/pipeline setup needed."""
    steps = []
    steps.append({"type": "fetch", "engine": body.engine})
    if body.normalize:
        steps.append({"type": "snapshot", "normalize": body.normalize})
    parse_step: dict[str, Any] = {"type": "parse", "format": body.parse}
    if body.selector:
        parse_step["selector"] = body.selector
    if body.jsonpath:
        parse_step["jsonpath"] = body.jsonpath
    if body.row_key:
        parse_step["row_key"] = body.row_key
    steps.append(parse_step)
    steps.append({"type": "output", "formats": body.output_formats})
    if body.diff_enabled:
        steps.append({"type": "diff", "enabled": True, "mode": body.diff_mode})

    spec = parse_pipeline_spec({"steps": steps})

    result = await execute_pipeline(
        source_url=body.url, spec=spec, cas=cas,
    )

    if result.status == "failed":
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"error_code": result.error_code, "error_detail": result.error_detail},
        )

    now = _now_iso()
    spec_sha256 = spec.compute_sha256()

    # Auto-create ephemeral source, pipeline, dataset
    src_id = source_id()
    src = Source(id=src_id, type="http_url", config_json=json.dumps({"url": body.url}), created_at=now)
    db.add(src)

    pl_id = pipeline_id()
    pl = Pipeline(
        id=pl_id, version=1, name="quick_run",
        spec_json=canonical_json(spec.model_dump(mode="json")),
        spec_sha256=spec_sha256, created_at=now,
    )
    db.add(pl)

    ds_id = dataset_id()
    slug = f"quick-{ds_id}"
    ds = Dataset(id=ds_id, name="Quick Run", slug=slug, created_at=now, updated_at=now)
    db.add(ds)

    rid = run_id()
    snap = Snapshot(
        id=result.snapshot_id, source_id=src_id, captured_at=now,
        raw_sha256=result.snapshot_raw_sha256,
        normalized_sha256=result.snapshot_normalized_sha256,
        raw_ref=result.snapshot_raw_ref,
        headers_json=result.snapshot_headers_json,
        fetch_meta_json=result.snapshot_fetch_meta_json,
    )
    db.add(snap)

    run = Run(
        id=rid, dataset_id=ds_id, pipeline_id=pl_id, pipeline_version=1,
        snapshot_id=result.snapshot_id, status=result.status,
        started_at=now, finished_at=now, run_sha256=result.run_sha256,
    )
    db.add(run)

    for sr in result.steps:
        step = RunStep(
            run_id=rid, idx=sr.idx, step_name=sr.step_name,
            input_sha256=sr.input_sha256, output_sha256=sr.output_sha256,
            logs_sha256=sr.logs_sha256, status=sr.status,
            started_at=sr.started_at, finished_at=sr.finished_at,
        )
        db.add(step)

    art_dicts = []
    for ar in result.artifacts:
        artifact = Artifact(
            id=ar.id, run_id=rid, type=ar.type,
            sha256=ar.sha256, ref=ar.ref,
            size_bytes=ar.size_bytes, created_at=now,
        )
        db.add(artifact)
        art_dicts.append({"type": ar.type, "sha256": ar.sha256, "size_bytes": ar.size_bytes})

    proof = Proof(
        id=result.proof_id, run_id=rid, snapshot_id=result.snapshot_id,
        proof_sha256=result.proof_sha256, visibility="private",
        evidence_level=2, created_at=now,
    )
    db.add(proof)
    await db.flush()

    return QuickRunResponse(
        data=result.parsed_data,
        proof_id=result.proof_id,
        proof_sha256=result.proof_sha256,
        proof_url=f"/p/{result.proof_id}",
        run_id=rid,
        run_sha256=result.run_sha256,
        snapshot_sha256=result.snapshot_raw_sha256,
        pipeline_spec_sha256=spec_sha256,
        artifacts=art_dicts,
    )


@router.post("/diff")
async def quick_diff(
    body: QuickDiffRequest, db: DbDep, cas: CasDep, auth: AuthDep
) -> QuickDiffResponse:
    """One-shot diff: fetch URL, compare against provided previous_data."""
    steps = [
        {"type": "fetch", "engine": body.engine},
        {"type": "parse", "format": body.parse,
         **({"selector": body.selector} if body.selector else {}),
         **({"jsonpath": body.jsonpath} if body.jsonpath else {}),
         **({"row_key": body.row_key} if body.row_key else {})},
        {"type": "output", "formats": ["json"]},
        {"type": "diff", "enabled": True, "mode": body.diff_mode},
    ]
    spec = parse_pipeline_spec({"steps": steps})
    result = await execute_pipeline(
        source_url=body.url, spec=spec, cas=cas,
        previous_output=body.previous_data,
        previous_row_key=body.row_key,
    )
    if result.status == "failed":
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"error_code": result.error_code, "error_detail": result.error_detail},
        )

    diff_data = None
    for ar in result.artifacts:
        if ar.type.startswith("diff_"):
            raw = cas.get(ar.sha256)
            if raw:
                diff_data = json.loads(raw)
            break

    return QuickDiffResponse(
        data=result.parsed_data,
        diff=diff_data,
        proof_id=result.proof_id,
        proof_sha256=result.proof_sha256,
    )


@router.post("/proof")
async def quick_proof(
    body: QuickProofRequest, db: DbDep, cas: CasDep, auth: AuthDep
) -> QuickProofResponse:
    """Wrap arbitrary data as a verifiable proof — no fetch needed."""
    from traceapi.core.hashing import compute_proof_sha256, compute_run_sha256, sha256_bytes
    from traceapi.core.ids import proof_id as gen_proof_id, artifact_id as gen_art_id

    now = _now_iso()
    data_bytes = canonical_json(body.data).encode("utf-8")
    data_sha256 = sha256_bytes(data_bytes)
    cas.put(data_bytes)

    spec_sha256 = sha256_str("user_input_proof")
    run_sha = compute_run_sha256(data_sha256, spec_sha256, [], data_sha256, [data_sha256])
    prf_sha = compute_proof_sha256(run_sha, data_sha256, spec_sha256, [data_sha256])
    prf_id = gen_proof_id()

    src_id = source_id()
    src = Source(id=src_id, type="upload", config_json=json.dumps({"source": body.source_description}), created_at=now)
    db.add(src)

    snap = Snapshot(
        id=f"snap_input_{prf_id}", source_id=src_id, captured_at=now,
        raw_sha256=data_sha256, raw_ref=data_sha256,
        fetch_meta_json=json.dumps({"engine": "user_input", "source": body.source_description}),
    )
    db.add(snap)

    ds_id = dataset_id()
    ds = Dataset(id=ds_id, name="Quick Proof", slug=f"qp-{ds_id}", created_at=now, updated_at=now)
    db.add(ds)

    pl_id = pipeline_id()
    pl = Pipeline(id=pl_id, version=1, name="user_input", spec_json='{"steps":[]}', spec_sha256=spec_sha256, created_at=now)
    db.add(pl)

    rid = run_id()
    run = Run(
        id=rid, dataset_id=ds_id, pipeline_id=pl_id, pipeline_version=1,
        snapshot_id=snap.id, status="success",
        started_at=now, finished_at=now, run_sha256=run_sha,
    )
    db.add(run)

    aid = gen_art_id()
    art = Artifact(id=aid, run_id=rid, type="json", sha256=data_sha256, ref=data_sha256, size_bytes=len(data_bytes), created_at=now)
    db.add(art)

    proof = Proof(
        id=prf_id, run_id=rid, snapshot_id=snap.id,
        proof_sha256=prf_sha, visibility="private",
        evidence_level=0, created_at=now,
    )
    db.add(proof)
    await db.flush()

    return QuickProofResponse(
        proof_id=prf_id,
        proof_sha256=prf_sha,
        proof_url=f"/p/{prf_id}",
        artifact_sha256=data_sha256,
    )
