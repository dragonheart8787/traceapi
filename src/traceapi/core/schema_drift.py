"""Schema inference from parsed rows and drift detection (added/removed/type change)."""

from __future__ import annotations

import json
from typing import Any

from traceapi.core.hashing import canonical_json, sha256_str


def infer_schema_from_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Infer a JSON schema-like structure from a list of row dicts.
    Returns { "fields": { "field_name": { "type": "string"|"number"|"integer"|"boolean"|"array"|"object", "nullable": bool } } }
    """
    if not rows:
        return {"fields": {}}

    fields: dict[str, dict[str, Any]] = {}
    for row in rows:
        for k, v in row.items():
            if k not in fields:
                fields[k] = {"type": _infer_type(v), "nullable": v is None}
            else:
                t = _infer_type(v)
                if t != fields[k]["type"]:
                    fields[k]["type"] = "string"  # conservative: allow string for mixed
                if v is None:
                    fields[k]["nullable"] = True

    return {"fields": fields}


def _infer_type(v: Any) -> str:
    if v is None:
        return "string"
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, int):
        return "integer"
    if isinstance(v, float):
        return "number"
    if isinstance(v, str):
        return "string"
    if isinstance(v, list):
        return "array"
    if isinstance(v, dict):
        return "object"
    return "string"


def schema_sha256(schema_dict: dict[str, Any]) -> str:
    return sha256_str(canonical_json(schema_dict))


def compute_schema_diff(
    old_schema: dict[str, Any],
    new_schema: dict[str, Any],
) -> dict[str, Any]:
    """
    Compute diff between two inferred schemas.
    Returns { "added": [fields], "removed": [fields], "type_changed": [{"field": str, "old": str, "new": str}] }
    """
    old_f = old_schema.get("fields") or {}
    new_f = new_schema.get("fields") or {}

    added = [f for f in new_f if f not in old_f]
    removed = [f for f in old_f if f not in new_f]
    type_changed = []
    for f in old_f:
        if f in new_f and old_f[f].get("type") != new_f[f].get("type"):
            type_changed.append({
                "field": f,
                "old_type": old_f[f].get("type"),
                "new_type": new_f[f].get("type"),
            })

    return {
        "added": added,
        "removed": removed,
        "type_changed": type_changed,
        "has_breaking": len(removed) > 0 or len(type_changed) > 0,
    }
