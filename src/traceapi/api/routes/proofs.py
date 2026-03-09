"""Proof query and replay routes."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from traceapi.api.deps import AuthDep, CasDep, DbDep
from traceapi.api.schemas.proofs import ProofArtifact, ProofOut, ReplayResponse
from traceapi.core.ids import run_id as gen_run_id
from traceapi.engine.pipeline_spec import parse_pipeline_spec
from traceapi.engine.replay import replay_from_snapshot
from fastapi.responses import FileResponse, HTMLResponse

from traceapi.store.models import Artifact, Pipeline, Proof, Run, RunStep, Snapshot

router = APIRouter(prefix="/v1/proofs", tags=["proofs"])


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@router.get("/{proof_id}")
async def get_proof(proof_id: str, db: DbDep, cas: CasDep, auth: AuthDep) -> ProofOut:
    proof = await db.get(Proof, proof_id)
    if not proof:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Proof not found")

    run = await db.get(Run, proof.run_id)
    snapshot = await db.get(Snapshot, proof.snapshot_id)

    arts_result = await db.execute(
        select(Artifact).where(Artifact.run_id == proof.run_id)
    )
    artifacts = [
        ProofArtifact(id=a.id, type=a.type, sha256=a.sha256, size_bytes=a.size_bytes)
        for a in arts_result.scalars().all()
    ]

    pl_result = await db.execute(
        select(Pipeline).where(
            Pipeline.id == run.pipeline_id, Pipeline.version == run.pipeline_version
        )
    )
    pl = pl_result.scalar_one_or_none()

    return ProofOut(
        id=proof.id,
        run_id=proof.run_id,
        snapshot_id=proof.snapshot_id,
        proof_sha256=proof.proof_sha256,
        visibility=proof.visibility,
        created_at=proof.created_at,
        run_sha256=run.run_sha256 if run else None,
        pipeline_spec_sha256=pl.spec_sha256 if pl else None,
        snapshot_raw_sha256=snapshot.raw_sha256 if snapshot else None,
        artifacts=artifacts,
    )


@router.post("/{proof_id}/replay")
async def replay_proof(
    proof_id: str, db: DbDep, cas: CasDep, auth: AuthDep
) -> ReplayResponse:
    """Replay a proof: re-run the pipeline from the same snapshot."""
    proof = await db.get(Proof, proof_id)
    if not proof:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Proof not found")

    original_run = await db.get(Run, proof.run_id)
    if not original_run:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Original run not found")

    snapshot = await db.get(Snapshot, proof.snapshot_id)
    if not snapshot:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Snapshot not found")

    pl_result = await db.execute(
        select(Pipeline).where(
            Pipeline.id == original_run.pipeline_id,
            Pipeline.version == original_run.pipeline_version,
        )
    )
    pl = pl_result.scalar_one_or_none()
    if not pl:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pipeline spec not found")

    spec = parse_pipeline_spec(pl.spec_json)

    replay_result = await replay_from_snapshot(
        snapshot_raw_sha256=snapshot.raw_sha256,
        snapshot_id_val=snapshot.id,
        spec=spec,
        cas=cas,
    )

    now = _now_iso()
    new_rid = gen_run_id()
    new_run = Run(
        id=new_rid,
        dataset_id=original_run.dataset_id,
        pipeline_id=original_run.pipeline_id,
        pipeline_version=original_run.pipeline_version,
        snapshot_id=snapshot.id,
        status=replay_result.status,
        started_at=now,
        finished_at=now,
        run_sha256=replay_result.run_sha256,
        parent_proof_id=proof_id,
    )
    db.add(new_run)

    for sr in replay_result.steps:
        step = RunStep(
            run_id=new_rid, idx=sr.idx, step_name=sr.step_name,
            input_sha256=sr.input_sha256, output_sha256=sr.output_sha256,
            logs_sha256=sr.logs_sha256, status=sr.status,
            started_at=sr.started_at, finished_at=sr.finished_at,
        )
        db.add(step)

    for ar in replay_result.artifacts:
        artifact = Artifact(
            id=ar.id, run_id=new_rid, type=ar.type,
            sha256=ar.sha256, ref=ar.ref,
            size_bytes=ar.size_bytes, created_at=now,
        )
        db.add(artifact)

    new_proof = Proof(
        id=replay_result.proof_id,
        run_id=new_rid,
        snapshot_id=snapshot.id,
        proof_sha256=replay_result.proof_sha256,
        visibility="private",
        evidence_level=2,
        created_at=now,
    )
    db.add(new_proof)
    await db.flush()

    return ReplayResponse(
        new_proof_id=replay_result.proof_id,
        new_run_id=new_rid,
        new_proof_sha256=replay_result.proof_sha256,
        match_original=replay_result.proof_sha256 == proof.proof_sha256,
    )


@router.get("/{proof_id}/export/html", response_class=HTMLResponse)
async def export_proof_html(
    proof_id: str, db: DbDep, cas: CasDep, auth: AuthDep
):
    """Export proof as single proof.html file (F3)."""
    from traceapi.bundle.embed_viewer import export_proof_html as do_export
    from traceapi.bundle.export import build_manifest_from_db

    proof = await db.get(Proof, proof_id)
    if not proof:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Proof not found")

    run = await db.get(Run, proof.run_id)
    snapshot = await db.get(Snapshot, proof.snapshot_id)
    pl_result = await db.execute(
        select(Pipeline).where(
            Pipeline.id == run.pipeline_id, Pipeline.version == run.pipeline_version
        )
    )
    pl = pl_result.scalar_one_or_none()
    if not pl:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pipeline not found")

    steps_result = await db.execute(
        select(RunStep).where(RunStep.run_id == run.id).order_by(RunStep.idx)
    )
    steps = [
        {"idx": s.idx, "step_name": s.step_name,
         "input_sha256": s.input_sha256, "output_sha256": s.output_sha256,
         "logs_sha256": s.logs_sha256}
        for s in steps_result.scalars().all()
    ]

    arts_result = await db.execute(select(Artifact).where(Artifact.run_id == run.id))
    artifacts = [
        {"type": a.type, "sha256": a.sha256, "size_bytes": a.size_bytes}
        for a in arts_result.scalars().all()
    ]

    from traceapi.store.models import Source
    source_url = ""
    src = await db.get(Source, snapshot.source_id) if getattr(snapshot, "source_id", None) else None
    if src:
        cfg = json.loads(src.config_json)
        source_url = cfg.get("url", "")

    manifest = build_manifest_from_db(
        proof_id=proof.id, proof_sha256=proof.proof_sha256,
        created_at=proof.created_at, run_id=run.id,
        run_sha256=run.run_sha256 or "", run_status=run.status,
        run_started_at=run.started_at, run_finished_at=run.finished_at,
        snapshot_raw_sha256=snapshot.raw_sha256,
        snapshot_normalized_sha256=snapshot.normalized_sha256,
        snapshot_captured_at=snapshot.captured_at,
        snapshot_fetch_meta=json.loads(snapshot.fetch_meta_json or "{}"),
        pipeline_id=pl.id, pipeline_version=pl.version,
        pipeline_spec_sha256=pl.spec_sha256,
        steps=steps, artifacts=artifacts, source_url=source_url,
    )

    import tempfile
    from pathlib import Path
    out = Path(tempfile.gettempdir()) / f"traceapi_{proof_id}.proof.html"
    do_export(manifest, cas, out)
    return FileResponse(out, media_type="text/html", filename=f"{proof_id}.proof.html")
