"""G3: Legal Evidence Pack — export for compliance/audit (summary + proof + audit trail)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def build_evidence_pack(
    proof_id: str,
    proof_sha256: str,
    run_id: str,
    run_status: str,
    dataset_name: str,
    change_summary: dict | None,
    audit_entries: list[dict],
    output_dir: Path,
    *,
    proof_zip_path: Path | None = None,
) -> dict:
    """Build legal evidence pack: index JSON + references to proof bundle and audit trail."""
    pack = {
        "type": "traceapi_legal_evidence_pack",
        "generated_at": _now_iso(),
        "proof_id": proof_id,
        "proof_sha256": proof_sha256,
        "run_id": run_id,
        "run_status": run_status,
        "dataset_name": dataset_name,
        "change_summary": change_summary or {},
        "audit_trail": audit_entries,
        "proof_bundle_path": str(proof_zip_path) if proof_zip_path else None,
    }
    index_path = output_dir / "evidence_index.json"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text(json.dumps(pack, indent=2, ensure_ascii=False), encoding="utf-8")
    return pack
