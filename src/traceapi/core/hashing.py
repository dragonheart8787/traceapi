"""SHA-256 hashing, canonical JSON, and hash chain computation."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_str(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def canonical_json(obj: Any) -> str:
    """Deterministic JSON: sorted keys, no extra whitespace, ensure_ascii."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def canonical_json_hash(obj: Any) -> str:
    return sha256_str(canonical_json(obj))


def compute_run_sha256(
    snapshot_raw_sha256: str,
    spec_sha256: str,
    step_output_hashes: list[str],
    final_output_sha256: str,
    artifact_sha256s: list[str],
) -> str:
    parts = [
        snapshot_raw_sha256,
        spec_sha256,
        *step_output_hashes,
        final_output_sha256,
        *sorted(artifact_sha256s),
    ]
    combined = "|".join(parts)
    return sha256_str(combined)


def compute_proof_sha256(
    run_sha256: str,
    snapshot_raw_sha256: str,
    spec_sha256: str,
    artifact_sha256s: list[str],
) -> str:
    parts = [
        run_sha256,
        snapshot_raw_sha256,
        spec_sha256,
        *sorted(artifact_sha256s),
    ]
    combined = "|".join(parts)
    return sha256_str(combined)
