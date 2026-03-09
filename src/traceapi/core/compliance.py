"""Compliance Mode — enterprise audit trail and immutability controls.

When a dataset has compliance_mode enabled:
  - Proofs / runs / snapshots CANNOT be deleted
  - All runs MUST be signed (if signing keys are configured)
  - Full audit trail is maintained
  - Export includes compliance metadata
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def check_compliance(db: Any, dataset_id: str) -> dict[str, Any]:
    """Read compliance status for a dataset."""
    from traceapi.store.models import Dataset
    ds = await db.get(Dataset, dataset_id)
    if not ds:
        return {"enabled": False}

    meta = _parse_meta(ds)
    from traceapi.core.audit_trail import read_audit_trail
    trail = await read_audit_trail(db, dataset_id)
    if not trail and meta.get("audit_trail"):
        trail = meta.get("audit_trail", [])[-100:][::-1]
    return {
        "enabled": meta.get("compliance_mode", False),
        "no_delete": meta.get("compliance_no_delete", False),
        "require_signature": meta.get("compliance_require_signature", False),
        "audit_trail": trail,
        "enabled_at": meta.get("compliance_enabled_at"),
        "legal_hold": meta.get("legal_hold", False),
        "legal_hold_reason": meta.get("legal_hold_reason"),
        "legal_hold_at": meta.get("legal_hold_at"),
    }


async def enable_compliance(db: Any, dataset_id: str, require_signature: bool = True) -> dict[str, Any]:
    """Enable compliance mode for a dataset. This is a one-way operation (cannot be disabled without admin)."""
    from traceapi.store.models import Dataset
    ds = await db.get(Dataset, dataset_id)
    if not ds:
        return {"error": "not_found"}

    meta = _parse_meta(ds)
    if meta.get("compliance_mode"):
        return {"status": "already_enabled"}

    meta["compliance_mode"] = True
    meta["compliance_no_delete"] = True
    meta["compliance_require_signature"] = require_signature
    meta["compliance_enabled_at"] = _now_iso()
    ds.description = json.dumps(meta, ensure_ascii=False)
    await append_audit(db, dataset_id, "compliance_enabled", {"require_signature": require_signature})
    return {"status": "enabled", "require_signature": require_signature}


async def set_legal_hold(db: Any, dataset_id: str, enabled: bool, reason: str | None = None) -> dict[str, Any]:
    """Enable or disable legal hold. Legal hold freezes all data modifications and GC."""
    from traceapi.store.models import Dataset
    ds = await db.get(Dataset, dataset_id)
    if not ds:
        return {"error": "not_found"}

    meta = _parse_meta(ds)
    if enabled:
        meta["legal_hold"] = True
        meta["legal_hold_at"] = _now_iso()
        meta["legal_hold_reason"] = reason or "Legal hold enabled"
        ds.description = json.dumps(meta, ensure_ascii=False)
        await append_audit(db, dataset_id, "legal_hold_enabled", {"reason": reason})
    else:
        meta["legal_hold"] = False
        meta["legal_hold_cleared_at"] = _now_iso()
        ds.description = json.dumps(meta, ensure_ascii=False)
        await append_audit(db, dataset_id, "legal_hold_cleared")
    return {"status": "legal_hold_enabled" if enabled else "legal_hold_cleared", "enabled": enabled}


async def append_audit(db: Any, dataset_id: str, action: str, details: dict | None = None) -> None:
    """Append an audit trail entry. Uses audit_trail table + WAL when available."""
    from traceapi.core.audit_trail import append_audit as _append
    await _append(db, dataset_id, action, details)


async def can_delete(db: Any, dataset_id: str) -> tuple[bool, str]:
    """Check if a dataset's resources can be deleted."""
    status = await check_compliance(db, dataset_id)
    if status.get("legal_hold"):
        return False, "Dataset is in legal hold: all modifications and deletions are prohibited"
    if status.get("no_delete"):
        return False, "Dataset is in compliance mode: deletion is prohibited"
    return True, ""


def has_legal_hold_or_gc_frozen(ds: Any) -> bool:
    """Check if dataset has legal hold or gc_frozen (for GC to skip)."""
    meta = _parse_meta(ds)
    return meta.get("legal_hold", False) or meta.get("gc_frozen", False)


def _parse_meta(ds: Any) -> dict:
    desc = getattr(ds, "description", None) or ""
    if isinstance(desc, str) and desc.strip().startswith("{"):
        try:
            return json.loads(desc)
        except json.JSONDecodeError as e:
            logger.warning("compliance: failed to parse dataset description JSON: %s", e)
    return {"_text": desc} if desc else {}
