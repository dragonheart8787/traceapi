"""Pipeline version management routes."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import func, select

from traceapi.api.deps import AuthDep, DbDep
from traceapi.api.schemas.pipelines import PipelineCreate, PipelineDetailOut, PipelineVersionOut
from traceapi.core.hashing import canonical_json, sha256_str
from traceapi.core.ids import pipeline_id
from traceapi.store.models import Pipeline

router = APIRouter(prefix="/v1/pipelines", tags=["pipelines"])


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_pipeline(body: PipelineCreate, db: DbDep, auth: AuthDep) -> PipelineDetailOut:
    """Create a new pipeline version. If pipeline_id is provided, creates a new version."""
    now = datetime.now(timezone.utc).isoformat()
    spec_json_str = canonical_json(body.spec)
    spec_hash = sha256_str(spec_json_str)

    pl_id = body.pipeline_id or pipeline_id()

    # Determine next version
    result = await db.execute(
        select(func.max(Pipeline.version)).where(Pipeline.id == pl_id)
    )
    max_ver = result.scalar()
    next_ver = (max_ver or 0) + 1

    pl = Pipeline(
        id=pl_id,
        version=next_ver,
        name=body.name,
        spec_json=spec_json_str,
        spec_sha256=spec_hash,
        created_at=now,
    )
    db.add(pl)
    await db.flush()

    return PipelineDetailOut(
        id=pl.id,
        version=pl.version,
        name=pl.name,
        spec_json=json.loads(pl.spec_json),
        spec_sha256=pl.spec_sha256,
        created_at=pl.created_at,
    )


@router.get("/{pipeline_id}")
async def list_pipeline_versions(
    pipeline_id: str, db: DbDep, auth: AuthDep
) -> list[PipelineVersionOut]:
    result = await db.execute(
        select(Pipeline)
        .where(Pipeline.id == pipeline_id)
        .order_by(Pipeline.version.desc())
    )
    versions = result.scalars().all()
    if not versions:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pipeline not found")
    return [
        PipelineVersionOut(
            id=v.id, version=v.version, name=v.name,
            spec_sha256=v.spec_sha256, created_at=v.created_at,
        )
        for v in versions
    ]


@router.get("/{pipeline_id}/versions/{version}")
async def get_pipeline_version(
    pipeline_id: str, version: int, db: DbDep, auth: AuthDep
) -> PipelineDetailOut:
    result = await db.execute(
        select(Pipeline).where(Pipeline.id == pipeline_id, Pipeline.version == version)
    )
    pl = result.scalar_one_or_none()
    if not pl:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pipeline version not found")
    return PipelineDetailOut(
        id=pl.id,
        version=pl.version,
        name=pl.name,
        spec_json=json.loads(pl.spec_json),
        spec_sha256=pl.spec_sha256,
        created_at=pl.created_at,
    )
