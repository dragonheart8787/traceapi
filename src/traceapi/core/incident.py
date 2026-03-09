"""Incident Mode — auto-escalation on critical events.

When a dataset enters incident mode:
  - GC is frozen (retention policies skip this dataset)
  - Polling frequency increases (scheduler hint)
  - All snapshots are retained
  - A timeline of events is maintained
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def check_and_escalate(
    db: Any,
    dataset_id: str,
    alert_type: str,
    severity: str,
) -> bool:
    """Check if a dataset should enter incident mode based on alert severity.

    Returns True if incident mode was activated or already active.
    """
    from traceapi.store.models import Dataset

    if severity != "critical":
        return False

    dataset = await db.get(Dataset, dataset_id)
    if not dataset:
        return False

    meta = _parse_meta(dataset)
    if meta.get("incident_mode"):
        meta.setdefault("incident_events", []).append({
            "type": alert_type, "severity": severity, "at": _now_iso(),
        })
        dataset.description = _encode_meta(dataset.description, meta)
        return True

    meta["incident_mode"] = True
    meta["incident_started_at"] = _now_iso()
    meta["incident_events"] = [{"type": alert_type, "severity": severity, "at": _now_iso()}]
    meta["gc_frozen"] = True
    meta["evidence_retention"] = True
    meta["high_priority_notify"] = True
    dataset.description = _encode_meta(dataset.description, meta)
    return True


async def resolve_incident(db: Any, dataset_id: str) -> bool:
    """Manually resolve incident mode for a dataset."""
    from traceapi.store.models import Dataset

    dataset = await db.get(Dataset, dataset_id)
    if not dataset:
        return False

    meta = _parse_meta(dataset)
    if not meta.get("incident_mode"):
        return False

    meta["incident_mode"] = False
    meta["incident_resolved_at"] = _now_iso()
    meta["gc_frozen"] = False
    dataset.description = _encode_meta(dataset.description, meta)
    return True


def get_incident_status(dataset: Any) -> dict[str, Any]:
    """Read incident status from dataset metadata."""
    meta = _parse_meta(dataset)
    return {
        "incident_mode": meta.get("incident_mode", False),
        "incident_started_at": meta.get("incident_started_at"),
        "incident_resolved_at": meta.get("incident_resolved_at"),
        "gc_frozen": meta.get("gc_frozen", False),
        "evidence_retention": meta.get("evidence_retention", False),
        "high_priority_notify": meta.get("high_priority_notify", False),
        "events": meta.get("incident_events", []),
    }


def _parse_meta(dataset: Any) -> dict:
    desc = getattr(dataset, "description", None) or ""
    if desc.startswith("{"):
        try:
            return json.loads(desc)
        except Exception:
            pass
    return {"_text": desc}


def _encode_meta(original_desc: str | None, meta: dict) -> str:
    return json.dumps(meta, ensure_ascii=False)
