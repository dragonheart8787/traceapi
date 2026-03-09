"""A5: Step-level cache for partial replay / resume. Skip parse/diff when cached."""

from __future__ import annotations

from datetime import datetime, timezone

from traceapi.store.db import get_session
from traceapi.store.models import StepCache


def _cache_key(snapshot_hash: str, pipeline_hash: str, step_idx: int) -> str:
    return f"{snapshot_hash}:{pipeline_hash}:{step_idx}"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def get_step_cache(
    snapshot_hash: str,
    pipeline_hash: str,
    step_idx: int,
) -> str | None:
    """Return cached output_sha256 if exists."""
    key = _cache_key(snapshot_hash, pipeline_hash, step_idx)
    async with get_session() as db:
        row = await db.get(StepCache, key)
        return row.output_sha256 if row else None


async def set_step_cache(
    snapshot_hash: str,
    pipeline_hash: str,
    step_idx: int,
    output_sha256: str,
) -> None:
    """Store step output in cache."""
    key = _cache_key(snapshot_hash, pipeline_hash, step_idx)
    async with get_session() as db:
        row = await db.get(StepCache, key)
        now = _now_iso()
        if row:
            row.output_sha256 = output_sha256
            row.created_at = now
        else:
            db.add(StepCache(
                cache_key=key,
                snapshot_hash=snapshot_hash,
                pipeline_hash=pipeline_hash,
                step_idx=step_idx,
                output_sha256=output_sha256,
                created_at=now,
            ))
