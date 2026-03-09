"""Search API — proof/dataset/run search with filters."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter, Query
from sqlalchemy import func, or_, select

from traceapi.api.deps import AuthDep, DbDep
from traceapi.api.schemas.search import SearchResultItem, SearchResponse
from traceapi.core.toolchain import replay_status
from traceapi.store.models import Dataset, Proof, Run

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/v1/search", tags=["search"])


def _search_base(db_query, q: str | None, dataset_id: str | None, dataset_slug: str | None,
                 status: str | None, from_ts: str | None, to_ts: str | None,
                 min_evidence: int | None):
    """Apply common filters to a select(Proof, Run, Dataset) query."""
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        db_query = db_query.where(
            or_(
                Proof.id.like(pattern),
                Run.id.like(pattern),
                Run.dataset_id.like(pattern),
                Dataset.slug.like(pattern),
                Dataset.name.like(pattern),
            )
        )
    if dataset_id:
        db_query = db_query.where(Run.dataset_id == dataset_id)
    if dataset_slug:
        db_query = db_query.where(Dataset.slug == dataset_slug)
    if status:
        db_query = db_query.where(Run.status == status)
    if from_ts:
        db_query = db_query.where(Proof.created_at >= from_ts)
    if to_ts:
        db_query = db_query.where(Proof.created_at <= to_ts)
    if min_evidence is not None:
        db_query = db_query.where(Proof.evidence_level >= min_evidence)
    return db_query


async def do_search(
    db: AsyncSession,
    *,
    q: str | None = None,
    dataset_id: str | None = None,
    dataset_slug: str | None = None,
    status: str | None = None,
    from_ts: str | None = None,
    to_ts: str | None = None,
    min_evidence: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[SearchResultItem], int]:
    """Run search and return (items, total). Shared by API and CLI."""
    base = (
        select(Proof, Run, Dataset)
        .join(Run, Proof.run_id == Run.id)
        .join(Dataset, Run.dataset_id == Dataset.id)
    )
    base = _search_base(base, q, dataset_id, dataset_slug, status, from_ts, to_ts, min_evidence)

    total_result = await db.execute(select(func.count()).select_from(base.subquery()))
    total = total_result.scalar() or 0

    stmt = base.order_by(Proof.created_at.desc()).limit(limit).offset(offset)
    result = await db.execute(stmt)
    rows = result.all()

    items = []
    for proof, run, dataset in rows:
        items.append(
            SearchResultItem(
                proof_id=proof.id,
                run_id=run.id,
                dataset_id=dataset.id,
                dataset_slug=dataset.slug,
                status=run.status,
                evidence_level=proof.evidence_level,
                created_at=proof.created_at,
                replay_status=replay_status(proof.toolchain_lock_sha256),
            )
        )
    return items, total


@router.get("", response_model=SearchResponse)
async def search(
    db: DbDep,
    auth: AuthDep,
    q: str | None = Query(None, description="Search in proof id, run id, dataset slug/name"),
    dataset_id: str | None = Query(None, description="Filter by dataset ID"),
    dataset_slug: str | None = Query(None, description="Filter by dataset slug"),
    status: str | None = Query(None, description="Filter by run status (e.g. success, failed)"),
    from_ts: str | None = Query(None, description="Proof created_at >= (ISO8601)"),
    to_ts: str | None = Query(None, description="Proof created_at <= (ISO8601)"),
    min_evidence: int | None = Query(None, ge=0, le=2, description="Minimum evidence_level"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> SearchResponse:
    """Search proofs with optional filters. Results ordered by created_at DESC."""
    items, total = await do_search(
        db, q=q, dataset_id=dataset_id, dataset_slug=dataset_slug,
        status=status, from_ts=from_ts, to_ts=to_ts, min_evidence=min_evidence,
        limit=limit, offset=offset,
    )
    return SearchResponse(items=items, total=total)
