"""Run trigger and query routes with idempotency and backpressure."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Query, status
from sqlalchemy import func, select

from traceapi.api.deps import AuthDep, CasDep, DbDep
from traceapi.api.schemas.runs import ArtifactOut, RunDetailOut, RunOut, RunStepOut, RunTrigger
from traceapi.config import settings
from traceapi.core.ids import run_id as gen_run_id
from traceapi.store.models import (
    Artifact,
    DatasetBinding,
    Pipeline,
    Proof,
    Run,
    RunRequest,
    RunStep,
    Source,
)
from traceapi.store.models import Dataset as DatasetModel

router = APIRouter(tags=["runs"])


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@router.post("/v1/datasets/{dataset_id}/runs", status_code=status.HTTP_202_ACCEPTED)
async def trigger_run(
    dataset_id: str,
    body: RunTrigger,
    db: DbDep,
    auth: AuthDep,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict:
    """Trigger a new pipeline run (async). Supports Idempotency-Key header."""
    # Idempotency check
    if idempotency_key:
        existing = await db.execute(
            select(RunRequest).where(RunRequest.idempotency_key == idempotency_key)
        )
        req = existing.scalar_one_or_none()
        if req:
            return {"run_id": req.run_id, "status": "already_created"}

    ds = await db.get(DatasetModel, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")

    binding_result = await db.execute(
        select(DatasetBinding).where(DatasetBinding.dataset_id == dataset_id)
    )
    binding = binding_result.scalar_one_or_none()
    if not binding:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Dataset has no source/pipeline binding. Use POST /v1/datasets/{id}/bind first.",
        )

    # Admission control: global cap (queued+leased+running)
    global_count = await db.execute(
        select(func.count()).select_from(Run).where(
            Run.status.in_(["queued", "leased", "running"])
        )
    )
    global_depth = global_count.scalar() or 0
    if global_depth >= settings.admission_max_global:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"System at capacity ({global_depth}/{settings.admission_max_global}). Retry later.",
            headers={"Retry-After": "60"},
        )

    # Backpressure: queue depth (queued+leased only)
    queue_count = await db.execute(
        select(func.count()).select_from(Run).where(Run.status.in_(["queued", "leased"]))
    )
    depth = queue_count.scalar() or 0
    if depth >= settings.max_queue_depth:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Queue full ({depth}/{settings.max_queue_depth}). Retry later.",
            headers={"Retry-After": "30"},
        )

    # Per-dataset concurrency check
    ds_active = await db.execute(
        select(func.count()).select_from(Run).where(
            Run.dataset_id == dataset_id,
            Run.status.in_(["queued", "leased", "running"]),
        )
    )
    ds_count = ds_active.scalar() or 0
    if ds_count >= settings.per_dataset_concurrency:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Dataset has {ds_count} active runs (limit: {settings.per_dataset_concurrency})",
            headers={"Retry-After": "10"},
        )

    rid = gen_run_id()
    now = _now_iso()
    run = Run(
        id=rid,
        dataset_id=dataset_id,
        pipeline_id=binding.pipeline_id,
        pipeline_version=binding.pipeline_version,
        status="queued",
        started_at=now,
        idempotency_key=idempotency_key,
        max_retries=settings.run_default_max_retries,
        priority=2,
        trigger_source="manual",
    )
    db.add(run)

    if idempotency_key:
        db.add(RunRequest(idempotency_key=idempotency_key, run_id=rid, created_at=now))

    await db.flush()

    if settings.use_celery_worker and settings.redis_url:
        try:
            from traceapi.worker.celery_tasks import process_run_task
            process_run_task.delay(rid)
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning("Celery enqueue failed (run %s): %s", rid, e)

    return {"run_id": rid, "status": "queued"}


@router.get("/v1/runs/{run_id}")
async def get_run(run_id: str, db: DbDep, cas: CasDep, auth: AuthDep) -> RunDetailOut:
    run = await db.get(Run, run_id)
    if not run:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Run not found")

    steps_result = await db.execute(
        select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.idx)
    )
    steps = [
        RunStepOut(
            idx=s.idx, step_name=s.step_name,
            input_sha256=s.input_sha256, output_sha256=s.output_sha256,
            status=s.status, started_at=s.started_at, finished_at=s.finished_at,
        )
        for s in steps_result.scalars().all()
    ]

    arts_result = await db.execute(
        select(Artifact).where(Artifact.run_id == run_id)
    )
    artifacts = [
        ArtifactOut(
            id=a.id, type=a.type, sha256=a.sha256,
            size_bytes=a.size_bytes, created_at=a.created_at,
        )
        for a in arts_result.scalars().all()
    ]

    proof_result = await db.execute(select(Proof).where(Proof.run_id == run_id).limit(1))
    proof = proof_result.scalar_one_or_none()

    return RunDetailOut(
        id=run.id,
        dataset_id=run.dataset_id,
        pipeline_id=run.pipeline_id,
        pipeline_version=run.pipeline_version,
        snapshot_id=run.snapshot_id,
        status=run.status,
        started_at=run.started_at,
        finished_at=run.finished_at,
        error_code=run.error_code,
        error_detail=run.error_detail,
        run_sha256=run.run_sha256,
        proof_id=proof.id if proof else None,
        proof_sha256=proof.proof_sha256 if proof else None,
        steps=steps,
        artifacts=artifacts,
    )


@router.get("/v1/datasets/{dataset_id}/runs")
async def list_dataset_runs(
    dataset_id: str,
    db: DbDep,
    auth: AuthDep,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> list[RunOut]:
    ds = await db.get(DatasetModel, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")

    result = await db.execute(
        select(Run)
        .where(Run.dataset_id == dataset_id)
        .order_by(Run.started_at.desc())
        .limit(limit)
        .offset(offset)
    )
    runs = []
    for r in result.scalars().all():
        proof_res = await db.execute(select(Proof).where(Proof.run_id == r.id).limit(1))
        proof = proof_res.scalar_one_or_none()
        runs.append(RunOut(
            id=r.id,
            dataset_id=r.dataset_id,
            pipeline_id=r.pipeline_id,
            pipeline_version=r.pipeline_version,
            snapshot_id=r.snapshot_id,
            status=r.status,
            started_at=r.started_at,
            finished_at=r.finished_at,
            error_code=r.error_code,
            error_detail=r.error_detail,
            run_sha256=r.run_sha256,
            proof_id=proof.id if proof else None,
            proof_sha256=proof.proof_sha256 if proof else None,
        ))
    return runs
