"""Dataset CRUD + bind + data (time-travel) + diff routes."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import delete, func, select, update

from traceapi.api.deps import AuthDep, CasDep, DbDep
from traceapi.api.schemas.datasets import (
    DatasetBindingOut,
    DatasetBindRequest,
    DatasetCreate,
    DatasetOut,
    DatasetUpdate,
)
from traceapi.api.schemas.runs import DataResponse, DiffResponse
from traceapi.core.ids import dataset_id
from traceapi.store.models import Artifact, DatasetBinding, Diff, Pipeline, Proof, Run
from traceapi.store.models import Dataset as DatasetModel

router = APIRouter(prefix="/v1/datasets", tags=["datasets"])


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dataset_to_out(ds: DatasetModel) -> DatasetOut:
    binding_out = None
    if ds.binding:
        binding_out = DatasetBindingOut(
            source_id=ds.binding.source_id,
            pipeline_id=ds.binding.pipeline_id,
            pipeline_version=ds.binding.pipeline_version,
            active=bool(ds.binding.active),
            created_at=ds.binding.created_at,
        )
    return DatasetOut(
        id=ds.id,
        name=ds.name,
        slug=ds.slug,
        description=ds.description,
        created_at=ds.created_at,
        updated_at=ds.updated_at,
        binding=binding_out,
    )


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_dataset(body: DatasetCreate, db: DbDep, auth: AuthDep) -> DatasetOut:
    existing = await db.execute(select(DatasetModel).where(DatasetModel.slug == body.slug))
    if existing.scalar_one_or_none():
        raise HTTPException(status.HTTP_409_CONFLICT, f"Slug '{body.slug}' already exists")

    now = _now_iso()
    ds = DatasetModel(
        id=dataset_id(),
        name=body.name,
        slug=body.slug,
        description=body.description,
        created_at=now,
        updated_at=now,
    )
    db.add(ds)
    await db.flush()
    await db.refresh(ds)
    return _dataset_to_out(ds)


@router.get("")
async def list_datasets(
    db: DbDep, auth: AuthDep,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> dict:
    total_r = await db.execute(select(func.count()).select_from(DatasetModel))
    total = total_r.scalar() or 0
    result = await db.execute(
        select(DatasetModel)
        .order_by(DatasetModel.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    items = [_dataset_to_out(ds) for ds in result.scalars().all()]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/{dataset_id}")
async def get_dataset(dataset_id: str, db: DbDep, auth: AuthDep) -> DatasetOut:
    ds = await db.get(DatasetModel, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")
    return _dataset_to_out(ds)


@router.patch("/{dataset_id}")
async def update_dataset(
    dataset_id: str, body: DatasetUpdate, db: DbDep, auth: AuthDep
) -> DatasetOut:
    ds = await db.get(DatasetModel, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")
    from traceapi.core.compliance import check_compliance
    compliance = await check_compliance(db, dataset_id)
    if compliance.get("legal_hold"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Dataset is in legal hold: modifications prohibited")
    if body.name is not None:
        ds.name = body.name
    if body.description is not None:
        ds.description = body.description
    ds.updated_at = _now_iso()
    await db.flush()
    await db.refresh(ds)
    return _dataset_to_out(ds)


@router.delete("/{dataset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_dataset(dataset_id: str, db: DbDep, auth: AuthDep):
    ds = await db.get(DatasetModel, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")
    from traceapi.core.compliance import can_delete
    ok, msg = await can_delete(db, dataset_id)
    if not ok:
        raise HTTPException(status.HTTP_403_FORBIDDEN, msg)
    await db.execute(delete(DatasetModel).where(DatasetModel.id == dataset_id))


@router.post("/{dataset_id}/bind", status_code=status.HTTP_200_OK)
async def bind_dataset(
    dataset_id: str, body: DatasetBindRequest, db: DbDep, auth: AuthDep
) -> DatasetBindingOut:
    ds = await db.get(DatasetModel, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")

    # Verify pipeline version exists
    pl = await db.execute(
        select(Pipeline).where(
            Pipeline.id == body.pipeline_id, Pipeline.version == body.pipeline_version
        )
    )
    if not pl.scalar_one_or_none():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pipeline version not found")

    existing = await db.execute(
        select(DatasetBinding).where(DatasetBinding.dataset_id == dataset_id)
    )
    old = existing.scalar_one_or_none()
    now = _now_iso()
    if old:
        old.source_id = body.source_id
        old.pipeline_id = body.pipeline_id
        old.pipeline_version = body.pipeline_version
        old.active = 1
        old.created_at = now
    else:
        binding = DatasetBinding(
            dataset_id=dataset_id,
            source_id=body.source_id,
            pipeline_id=body.pipeline_id,
            pipeline_version=body.pipeline_version,
            active=1,
            created_at=now,
        )
        db.add(binding)
    await db.flush()

    return DatasetBindingOut(
        source_id=body.source_id,
        pipeline_id=body.pipeline_id,
        pipeline_version=body.pipeline_version,
        active=True,
        created_at=now,
    )


@router.get("/{dataset_id}/data")
async def get_dataset_data(
    dataset_id: str,
    db: DbDep,
    cas: CasDep,
    auth: AuthDep,
    latest: bool = Query(False),
    at: str | None = Query(None, description="ISO timestamp"),
) -> DataResponse:
    """Time-travel data query.

    Semantics:
    - ``latest=true``: most recent successful run
    - ``at=ISO_TIME``: most recent successful run where ``finished_at <= at``
    - Returns 404 if no matching successful run exists
    """
    ds = await db.get(DatasetModel, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")

    query = (
        select(Run)
        .where(Run.dataset_id == dataset_id, Run.status == "success")
        .order_by(Run.finished_at.desc())
    )

    if at:
        query = query.where(Run.finished_at <= at)

    result = await db.execute(query.limit(1))
    run = result.scalar_one_or_none()
    if not run:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No successful run found for this time range")

    # Get the JSON output artifact
    art_result = await db.execute(
        select(Artifact).where(Artifact.run_id == run.id, Artifact.type == "json").limit(1)
    )
    artifact = art_result.scalar_one_or_none()
    data = None
    if artifact:
        raw = cas.get(artifact.sha256)
        if raw:
            data = json.loads(raw.decode("utf-8"))

    # Get proof info
    proof_result = await db.execute(select(Proof).where(Proof.run_id == run.id).limit(1))
    proof = proof_result.scalar_one_or_none()

    # Get pipeline spec_sha256
    pl_result = await db.execute(
        select(Pipeline).where(
            Pipeline.id == run.pipeline_id, Pipeline.version == run.pipeline_version
        )
    )
    pl = pl_result.scalar_one_or_none()

    return DataResponse(
        data=data,
        proof_id=proof.id if proof else None,
        proof_sha256=proof.proof_sha256 if proof else None,
        snapshot_raw_sha256=run.run_sha256,
        pipeline_spec_sha256=pl.spec_sha256 if pl else None,
        run_id=run.id,
    )


@router.get("/{dataset_id}/diff")
async def get_dataset_diff(
    dataset_id: str,
    db: DbDep,
    cas: CasDep,
    auth: AuthDep,
    from_run: str = Query(..., alias="from"),
    to_run: str = Query(..., alias="to"),
    type: str = Query("json"),
) -> DiffResponse:
    """Compute or retrieve diff between two runs."""
    ds = await db.get(DatasetModel, dataset_id)
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")

    # Check for existing diff
    diff_result = await db.execute(
        select(Diff).where(
            Diff.dataset_id == dataset_id,
            Diff.from_run_id == from_run,
            Diff.to_run_id == to_run,
            Diff.diff_type == type,
        ).limit(1)
    )
    existing_diff = diff_result.scalar_one_or_none()
    if existing_diff:
        diff_data_raw = cas.get(existing_diff.diff_sha256)
        diff_data = json.loads(diff_data_raw) if diff_data_raw else {}
        proof_result = await db.execute(
            select(Proof).where(Proof.run_id == to_run).limit(1)
        )
        proof = proof_result.scalar_one_or_none()
        return DiffResponse(
            diff=diff_data,
            diff_type=type,
            from_run_id=from_run,
            to_run_id=to_run,
            proof_id=proof.id if proof else None,
            proof_sha256=proof.proof_sha256 if proof else None,
        )

    # Compute diff on the fly from artifacts
    from_art = await db.execute(
        select(Artifact).where(Artifact.run_id == from_run, Artifact.type == "json").limit(1)
    )
    to_art = await db.execute(
        select(Artifact).where(Artifact.run_id == to_run, Artifact.type == "json").limit(1)
    )
    from_artifact = from_art.scalar_one_or_none()
    to_artifact = to_art.scalar_one_or_none()
    if not from_artifact or not to_artifact:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Run artifacts not found")

    from_data = json.loads(cas.get(from_artifact.sha256) or b"[]")
    to_data = json.loads(cas.get(to_artifact.sha256) or b"[]")

    if type == "table":
        from traceapi.engine.steps.diff_table import execute_diff_table
        diff_r = execute_diff_table(from_data, to_data, [], cas)
    else:
        from traceapi.engine.steps.diff_json import execute_diff_json
        diff_r = execute_diff_json(from_data, to_data, cas)

    proof_result = await db.execute(select(Proof).where(Proof.run_id == to_run).limit(1))
    proof = proof_result.scalar_one_or_none()

    return DiffResponse(
        diff=diff_r.diff_data,
        diff_type=type,
        from_run_id=from_run,
        to_run_id=to_run,
        proof_id=proof.id if proof else None,
        proof_sha256=proof.proof_sha256 if proof else None,
    )
