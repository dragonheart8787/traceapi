"""JSON diff step — compute structural differences between two JSON outputs."""

from __future__ import annotations

from typing import Any

from traceapi.core.cas import CAS
from traceapi.core.hashing import canonical_json, sha256_bytes


class DiffResult:
    def __init__(self, diff_data: dict, diff_bytes: bytes, diff_sha256: str):
        self.diff_data = diff_data
        self.diff_bytes = diff_bytes
        self.diff_sha256 = diff_sha256


def _diff_values(path: str, old: Any, new: Any) -> list[dict]:
    """Recursively diff two JSON values."""
    changes: list[dict] = []

    if type(old) != type(new):
        changes.append({"op": "replace", "path": path, "old": old, "new": new})
        return changes

    if isinstance(old, dict):
        all_keys = set(old.keys()) | set(new.keys())
        for k in sorted(all_keys):
            child_path = f"{path}/{k}"
            if k not in old:
                changes.append({"op": "add", "path": child_path, "value": new[k]})
            elif k not in new:
                changes.append({"op": "remove", "path": child_path, "old_value": old[k]})
            else:
                changes.extend(_diff_values(child_path, old[k], new[k]))
    elif isinstance(old, list):
        max_len = max(len(old), len(new))
        for i in range(max_len):
            child_path = f"{path}/{i}"
            if i >= len(old):
                changes.append({"op": "add", "path": child_path, "value": new[i]})
            elif i >= len(new):
                changes.append({"op": "remove", "path": child_path, "old_value": old[i]})
            else:
                changes.extend(_diff_values(child_path, old[i], new[i]))
    else:
        if old != new:
            changes.append({"op": "replace", "path": path, "old": old, "new": new})

    return changes


def execute_diff_json(
    old_data: Any,
    new_data: Any,
    cas: CAS,
) -> DiffResult:
    """Compute JSON diff between two data objects."""
    changes = _diff_values("", old_data, new_data)

    diff_data = {
        "type": "json",
        "total_changes": len(changes),
        "changes": changes,
        "summary": {
            "added": sum(1 for c in changes if c["op"] == "add"),
            "removed": sum(1 for c in changes if c["op"] == "remove"),
            "modified": sum(1 for c in changes if c["op"] == "replace"),
        },
    }

    diff_bytes = canonical_json(diff_data).encode("utf-8")
    digest = sha256_bytes(diff_bytes)
    cas.put(diff_bytes)

    return DiffResult(diff_data=diff_data, diff_bytes=diff_bytes, diff_sha256=digest)
