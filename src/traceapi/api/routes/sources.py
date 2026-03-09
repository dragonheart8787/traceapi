"""Source CRUD routes."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from traceapi.api.deps import AuthDep, DbDep
from traceapi.api.schemas.sources import SourceCreate, SourceOut
from traceapi.core.ids import source_id
from traceapi.store.models import Source

router = APIRouter(prefix="/v1/sources", tags=["sources"])


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_source(body: SourceCreate, db: DbDep, auth: AuthDep) -> SourceOut:
    now = datetime.now(timezone.utc).isoformat()
    src = Source(
        id=source_id(),
        type=body.type,
        config_json=json.dumps(body.config),
        created_at=now,
    )
    db.add(src)
    await db.flush()
    return SourceOut(
        id=src.id,
        type=src.type,
        config_json=json.loads(src.config_json),
        created_at=src.created_at,
    )


@router.get("")
async def list_sources(db: DbDep, auth: AuthDep) -> list[SourceOut]:
    result = await db.execute(select(Source).order_by(Source.created_at.desc()))
    return [
        SourceOut(
            id=s.id,
            type=s.type,
            config_json=json.loads(s.config_json),
            created_at=s.created_at,
        )
        for s in result.scalars().all()
    ]


@router.get("/{source_id}")
async def get_source(source_id: str, db: DbDep, auth: AuthDep) -> SourceOut:
    src = await db.get(Source, source_id)
    if not src:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Source not found")
    return SourceOut(
        id=src.id,
        type=src.type,
        config_json=json.loads(src.config_json),
        created_at=src.created_at,
    )
