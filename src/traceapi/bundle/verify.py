"""Verify a .proof.zip bundle — check all hashes match; optional strict/lenient schema validation."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any, Literal

from traceapi.bundle.schema_validate import validate_manifest_schema
from traceapi.core.hashing import sha256_bytes


def verify_bundle_from_zip(
    zip_path: Path,
    mode: Literal["strict", "lenient"] = "lenient",
    schema_version: str = "1.0",
) -> dict[str, Any]:
    """Verify a proof bundle's integrity.

    Returns dict with: verified (bool), details, errors.
    """
    errors: list[str] = []
    details: dict[str, Any] = {}

    if not zip_path.exists():
        return {"verified": False, "errors": ["File not found"], "details": {}}

    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            if "manifest.json" not in zf.namelist():
                return {"verified": False, "errors": ["Missing manifest.json"], "details": {}}

            manifest_data = json.loads(zf.read("manifest.json"))
            details["proof_id"] = manifest_data.get("proof_id")
            details["proof_sha256"] = manifest_data.get("proof_sha256")
            details["created_at"] = manifest_data.get("created_at")
            details["schema_version"] = manifest_data.get("schema_version", "1.0")

            # Schema validation (strict or lenient)
            schema_ok, schema_errors = validate_manifest_schema(
                manifest_data, mode=mode, schema_version=schema_version
            )
            if not schema_ok:
                errors.extend(schema_errors)

            # Verify each artifact
            artifacts = manifest_data.get("artifacts", [])
            verified_count = 0
            total_count = len(artifacts)

            for art in artifacts:
                expected_hash = art["sha256"]
                cas_path = art.get("cas_path", "")

                if cas_path in zf.namelist():
                    data = zf.read(cas_path)
                    actual_hash = sha256_bytes(data)
                    if actual_hash == expected_hash:
                        verified_count += 1
                    else:
                        errors.append(
                            f"Hash mismatch for {cas_path}: "
                            f"expected {expected_hash[:16]}..., got {actual_hash[:16]}..."
                        )
                else:
                    errors.append(f"Missing artifact: {cas_path}")

            # Verify snapshot if present
            snapshot = manifest_data.get("snapshot", {})
            raw_sha256 = snapshot.get("raw_sha256")
            if raw_sha256:
                snap_path = f"objects/sha256/{raw_sha256[:2]}/{raw_sha256[2:4]}/{raw_sha256}"
                if snap_path in zf.namelist():
                    data = zf.read(snap_path)
                    actual = sha256_bytes(data)
                    if actual == raw_sha256:
                        verified_count += 1
                        total_count += 1
                    else:
                        errors.append(f"Snapshot hash mismatch")
                        total_count += 1

            details["artifacts_verified"] = verified_count
            details["artifacts_total"] = total_count

    except zipfile.BadZipFile:
        return {"verified": False, "errors": ["Invalid zip file"], "details": {}}
    except Exception as e:
        return {"verified": False, "errors": [str(e)], "details": {}}

    verified = len(errors) == 0
    return {"verified": verified, "errors": errors, "details": details}


def verify_bundle_from_dir(bundle_dir: Path) -> dict[str, Any]:
    """Verify an extracted bundle directory."""
    manifest_path = bundle_dir / "manifest.json"
    if not manifest_path.exists():
        return {"verified": False, "errors": ["Missing manifest.json"], "details": {}}

    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    errors: list[str] = []
    details: dict[str, Any] = {
        "proof_id": manifest_data.get("proof_id"),
        "proof_sha256": manifest_data.get("proof_sha256"),
    }

    artifacts = manifest_data.get("artifacts", [])
    verified_count = 0

    for art in artifacts:
        expected = art["sha256"]
        cas_path = art.get("cas_path", "")
        full_path = bundle_dir / cas_path
        if full_path.exists():
            actual = sha256_bytes(full_path.read_bytes())
            if actual == expected:
                verified_count += 1
            else:
                errors.append(f"Hash mismatch: {cas_path}")
        else:
            errors.append(f"Missing: {cas_path}")

    details["artifacts_verified"] = verified_count
    details["artifacts_total"] = len(artifacts)

    return {"verified": len(errors) == 0, "errors": errors, "details": details}
