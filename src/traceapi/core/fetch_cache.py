"""ETag/Last-Modified cache for conditional fetches (A4)."""

from __future__ import annotations

from datetime import datetime, timezone

from traceapi.store.db import get_session
from traceapi.store.models import FetchCache


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def get_fetch_cache(source_id: str) -> dict | None:
    """Load cached etag/last_modified for source."""
    async with get_session() as db:
        row = await db.get(FetchCache, source_id)
        if not row:
            return None
        return {
            "etag": row.etag,
            "last_modified": row.last_modified,
        }


async def set_fetch_cache(source_id: str, etag: str | None, last_modified: str | None) -> None:
    """Update fetch cache after successful fetch."""
    async with get_session() as db:
        row = await db.get(FetchCache, source_id)
        now = _now_iso()
        if row:
            row.etag = etag
            row.last_modified = last_modified
            row.updated_at = now
        else:
            db.add(FetchCache(
                source_id=source_id,
                etag=etag,
                last_modified=last_modified,
                updated_at=now,
            ))
