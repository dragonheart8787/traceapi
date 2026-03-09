"""Bundle export, import, and verify routes."""

from __future__ import annotations

import json
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile, status
from sqlalchemy import select

from traceapi.api.deps import AuthDep, CasDep, DbDep
from traceapi.api.schemas.bundles import ExportResponse, ImportResponse, VerifyResponse
from traceapi.bundle.export import build_manifest_from_db, export_proof_bundle
from traceapi.bundle.import_ import import_proof_bundle
from traceapi.bundle.verify import verify_bundle_from_zip
from traceapi.config import settings
from traceapi.store.models import Artifact, Pipeline, Proof, Run, RunStep, Snapshot, Source

router = APIRouter(tags=["bundles"])


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@router.post("/v1/proofs/{proof_id}/export")
async def export_bundle(
    proof_id: str, db: DbDep, cas: CasDep, auth: AuthDep
) -> ExportResponse:
    """Export a proof as a .proof.zip bundle."""
    proof = await db.get(Proof, proof_id)
    if not proof:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Proof not found")

    run = await db.get(Run, proof.run_id)
    if not run:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Run not found")

    snapshot = await db.get(Snapshot, proof.snapshot_id)
    if not snapshot:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Snapshot not found")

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
        {
            "idx": s.idx, "step_name": s.step_name,
            "input_sha256": s.input_sha256, "output_sha256": s.output_sha256,
            "logs_sha256": s.logs_sha256,
        }
        for s in steps_result.scalars().all()
    ]

    arts_result = await db.execute(select(Artifact).where(Artifact.run_id == run.id))
    artifacts = [
        {"type": a.type, "sha256": a.sha256, "size_bytes": a.size_bytes}
        for a in arts_result.scalars().all()
    ]

    # Get source URL from source config
    source_url = ""
    src = await db.get(Source, snapshot.source_id)
    if src:
        config = json.loads(src.config_json)
        source_url = config.get("url", "")

    manifest = build_manifest_from_db(
        proof_id=proof.id,
        proof_sha256=proof.proof_sha256,
        created_at=proof.created_at,
        run_id=run.id,
        run_sha256=run.run_sha256 or "",
        run_status=run.status,
        run_started_at=run.started_at,
        run_finished_at=run.finished_at,
        snapshot_raw_sha256=snapshot.raw_sha256,
        snapshot_normalized_sha256=snapshot.normalized_sha256,
        snapshot_captured_at=snapshot.captured_at,
        snapshot_fetch_meta=json.loads(snapshot.fetch_meta_json),
        pipeline_id=pl.id,
        pipeline_version=pl.version,
        pipeline_spec_sha256=pl.spec_sha256,
        steps=steps,
        artifacts=artifacts,
        source_url=source_url,
    )

    out_dir = settings.bundles_dir / "exported"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{proof_id}.proof.zip"

    export_proof_bundle(manifest, cas, out_path)

    return ExportResponse(
        bundle_path=str(out_path),
        proof_id=proof.id,
        proof_sha256=proof.proof_sha256,
        size_bytes=out_path.stat().st_size,
    )


@router.post("/v1/bundles/import")
async def import_bundle(
    file: UploadFile, db: DbDep, cas: CasDep, auth: AuthDep
) -> ImportResponse:
    """Import a .proof.zip bundle into local storage."""
    if not file.filename or not file.filename.endswith(".proof.zip"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "File must be a .proof.zip")

    with tempfile.NamedTemporaryFile(suffix=".proof.zip", delete=False) as tmp:
        content = await file.read()
        tmp.write(content)
        tmp_path = Path(tmp.name)

    try:
        manifest, verified = import_proof_bundle(tmp_path, cas)
        # Save imported bundle
        import_dir = settings.bundles_dir / "imported" / manifest.proof_id
        import_dir.mkdir(parents=True, exist_ok=True)
        dest = import_dir / f"{manifest.proof_id}.proof.zip"
        shutil.copy2(tmp_path, dest)
    finally:
        tmp_path.unlink(missing_ok=True)

    return ImportResponse(
        proof_id=manifest.proof_id,
        proof_sha256=manifest.proof_sha256,
        verified=verified,
        message="Bundle imported successfully" if verified else "Bundle imported but verification failed",
    )


@router.get("/v1/bundles/{bundle_id}/verify")
async def verify_bundle(bundle_id: str, auth: AuthDep) -> VerifyResponse:
    """Verify a previously imported bundle."""
    # Check exported bundles first
    export_path = settings.bundles_dir / "exported" / f"{bundle_id}.proof.zip"
    import_path = settings.bundles_dir / "imported" / bundle_id / f"{bundle_id}.proof.zip"

    zip_path = None
    if export_path.exists():
        zip_path = export_path
    elif import_path.exists():
        zip_path = import_path

    if not zip_path:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Bundle not found")

    result = verify_bundle_from_zip(zip_path)
    return VerifyResponse(
        verified=result["verified"],
        proof_id=result["details"].get("proof_id"),
        proof_sha256=result["details"].get("proof_sha256"),
        details=result,
    )
