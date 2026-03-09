"""Storage garbage collection and retention enforcement."""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone, timedelta
from pathlib import Path

from sqlalchemy import delete, func, select

from traceapi.config import settings
from traceapi.core.compliance import has_legal_hold_or_gc_frozen
from traceapi.store.db import get_session, init_db
from traceapi.store.models import Artifact, Dataset, Proof, Run, Snapshot, StoragePolicy

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _days_ago(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


async def enforce_retention_policies() -> dict:
    """Apply retention policies: delete old runs and their artifacts."""
    stats = {"runs_deleted": 0, "artifacts_deleted": 0}

    async with get_session() as db:
        policies = (await db.execute(select(StoragePolicy))).scalars().all()

        for policy in policies:
            if policy.retention_days:
                cutoff = _days_ago(policy.retention_days)
                query = select(Run).where(Run.finished_at < cutoff, Run.status.in_(["success", "failed"]))
                if policy.dataset_id:
                    query = query.where(Run.dataset_id == policy.dataset_id)

                old_runs = (await db.execute(query)).scalars().all()
                for run in old_runs:
                    # Skip datasets in legal hold or incident (gc_frozen)
                    ds = await db.get(Dataset, run.dataset_id)
                    if ds and has_legal_hold_or_gc_frozen(ds):
                        continue
                    # Don't delete runs that have proofs unless they're very old
                    proof_result = await db.execute(select(Proof).where(Proof.run_id == run.id).limit(1))
                    if proof_result.scalar_one_or_none():
                        continue  # Keep proofed runs

                    await db.execute(delete(Artifact).where(Artifact.run_id == run.id))
                    await db.execute(delete(Run).where(Run.id == run.id))
                    stats["runs_deleted"] += 1

            if policy.max_runs and policy.dataset_id:
                count_result = await db.execute(
                    select(func.count()).select_from(Run).where(Run.dataset_id == policy.dataset_id)
                )
                total = count_result.scalar() or 0
                if total > policy.max_runs:
                    excess = total - policy.max_runs
                    old_runs = (await db.execute(
                        select(Run)
                        .where(Run.dataset_id == policy.dataset_id, Run.status.in_(["success", "failed"]))
                        .order_by(Run.finished_at)
                        .limit(excess)
                    )).scalars().all()
                    for run in old_runs:
                        ds = await db.get(Dataset, run.dataset_id)
                        if ds and has_legal_hold_or_gc_frozen(ds):
                            continue
                        proof_result = await db.execute(select(Proof).where(Proof.run_id == run.id).limit(1))
                        if proof_result.scalar_one_or_none():
                            continue
                        await db.execute(delete(Artifact).where(Artifact.run_id == run.id))
                        await db.execute(delete(Run).where(Run.id == run.id))
                        stats["runs_deleted"] += 1

    return stats


def collect_referenced_hashes() -> set[str]:
    """Collect all CAS hashes referenced by artifacts, snapshots, proofs (sync version for GC)."""
    import asyncio

    async def _collect():
        refs: set[str] = set()
        async with get_session() as db:
            arts = (await db.execute(select(Artifact.sha256))).scalars().all()
            refs.update(arts)
            snaps = (await db.execute(select(Snapshot.raw_sha256))).scalars().all()
            refs.update(snaps)
            norm = (await db.execute(
                select(Snapshot.normalized_sha256).where(Snapshot.normalized_sha256.isnot(None))
            )).scalars().all()
            refs.update(norm)
        return refs

    return asyncio.run(_collect())


def gc_unreferenced_objects(cas, dry_run: bool = True) -> dict:
    """Remove CAS objects not referenced by any artifact or snapshot. Supports filesystem and S3."""
    referenced = collect_referenced_hashes()
    stats = {"checked": 0, "unreferenced": 0, "freed_bytes": 0}

    root = getattr(cas, "root", None)
    if root is not None:
        return _gc_filesystem(cas, root, referenced, dry_run, stats)

    # S3 backend: list objects, delete unreferenced
    if hasattr(cas, "list_object_digests") and hasattr(cas, "delete_objects_batch"):
        return _gc_s3(cas, referenced, dry_run, stats)

    return stats


def _gc_filesystem(cas, root: Path, referenced: set[str], dry_run: bool, stats: dict) -> dict:
    if not root.exists():
        return stats
    skip_delete = getattr(cas, "immutable", False)
    for dirpath, dirnames, filenames in os.walk(root):
        for fname in filenames:
            if fname == ".tmp":
                continue
            stats["checked"] += 1
            if fname not in referenced:
                stats["unreferenced"] += 1
                fpath = Path(dirpath) / fname
                size = fpath.stat().st_size
                if not dry_run and not skip_delete:
                    fpath.unlink()
                    stats["freed_bytes"] += size
                else:
                    stats["freed_bytes"] += size
    return stats


def _gc_s3(cas, referenced: set[str], dry_run: bool, stats: dict) -> dict:
    """GC for S3/MinIO CAS: list objects, delete unreferenced."""
    try:
        objects = cas.list_object_digests()
    except Exception as e:
        logger.warning("S3 list_object_digests failed: %s", e)
        return stats

    unreferenced_digests: list[str] = []
    for digest, size in objects:
        stats["checked"] += 1
        if digest not in referenced:
            stats["unreferenced"] += 1
            stats["freed_bytes"] += size
            unreferenced_digests.append(digest)

    if unreferenced_digests and not dry_run and not getattr(cas, "immutable", False):
        try:
            deleted = cas.delete_objects_batch(unreferenced_digests)
            logger.info("S3 GC deleted %d unreferenced objects", deleted)
        except Exception as e:
            logger.warning("S3 delete_objects_batch failed: %s", e)
    return stats


def get_storage_usage(cas) -> dict:
    """Report current storage usage. Supports filesystem and S3 CAS."""
    total_size = 0
    total_objects = 0
    root = getattr(cas, "root", None)
    if root is not None and root.exists():
        for dirpath, _, filenames in os.walk(root):
            for fname in filenames:
                fpath = Path(dirpath) / fname
                total_size += fpath.stat().st_size
                total_objects += 1
    elif hasattr(cas, "list_object_digests"):
        try:
            for digest, size in cas.list_object_digests():
                total_objects += 1
                total_size += size
        except Exception:
            pass

    max_bytes = settings.storage_max_gb * 1024 * 1024 * 1024
    usage_pct = round((total_size / max_bytes) * 100, 1) if max_bytes > 0 else 0

    return {
        "total_objects": total_objects,
        "total_bytes": total_size,
        "total_mb": round(total_size / (1024 * 1024), 2),
        "total_gb": round(total_size / (1024 * 1024 * 1024), 4),
        "max_gb": settings.storage_max_gb,
        "usage_pct": usage_pct,
    }
