"""Audit trail — append-only, batch-flushed. Decoupled from dataset.description for high-write scenarios."""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from traceapi.config import settings

logger = logging.getLogger(__name__)

_audit_buffer: deque[dict] = deque(maxlen=10_000)
_audit_flush_task: asyncio.Task | None = None
_audit_wal_path: Path | None = None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_wal_path() -> Path:
    global _audit_wal_path
    if _audit_wal_path is None:
        _audit_wal_path = settings.home / "logs" / "audit.wal.jsonl"
    return _audit_wal_path


def _append_to_wal(entry: dict) -> None:
    """Append to local WAL file (non-blocking, fire-and-forget)."""
    try:
        path = _get_wal_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception as e:
        logger.warning("Audit WAL write failed: %s", e)


async def append_audit(db: Any, dataset_id: str, action: str, details: dict | None = None) -> None:
    """Append audit entry. Uses audit_trail table when available; falls back to WAL + dataset.description."""
    from traceapi.store.models import Dataset

    ds = await db.get(Dataset, dataset_id)
    if not ds:
        return

    meta = {}
    if ds.description and isinstance(ds.description, str) and ds.description.strip().startswith("{"):
        try:
            meta = json.loads(ds.description)
        except json.JSONDecodeError:
            pass

    if not meta.get("compliance_mode"):
        return

    entry = {"action": action, "at": _now_iso(), "dataset_id": dataset_id}
    if details:
        entry["details"] = details

    _append_to_wal(entry)

    try:
        from traceapi.store.models import AuditTrail
        if hasattr(db, "add"):
            row = AuditTrail(
                dataset_id=dataset_id,
                action=action,
                at=entry["at"],
                details=json.dumps(details, ensure_ascii=False) if details else None,
            )
            db.add(row)
    except Exception as e:
        if "no such table" not in str(e).lower() and "audit_trail" not in str(e).lower():
            logger.warning("Audit trail DB write failed: %s", e)
        meta.setdefault("audit_trail", []).append(
            {"action": action, "at": entry["at"], **({"details": details} if details else {})}
        )
        ds.description = json.dumps(meta, ensure_ascii=False)


async def read_audit_trail(db: Any, dataset_id: str, limit: int = 500) -> list[dict]:
    """Read audit trail from audit_trail table; fallback to dataset.description."""
    try:
        from sqlalchemy import select
        from traceapi.store.models import AuditTrail

        result = await db.execute(
            select(AuditTrail)
            .where(AuditTrail.dataset_id == dataset_id)
            .order_by(AuditTrail.id.desc())
            .limit(limit)
        )
        rows = result.scalars().all()
        return [
            {"action": r.action, "at": r.at, "details": json.loads(r.details) if r.details else None}
            for r in rows
        ]
    except Exception:
        pass

    from traceapi.store.models import Dataset
    ds = await db.get(Dataset, dataset_id)
    if not ds or not ds.description:
        return []
    try:
        meta = json.loads(ds.description)
        trail = meta.get("audit_trail", [])
        return trail[-limit:][::-1]
    except json.JSONDecodeError:
        return []
