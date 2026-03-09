"""Export a proof as a .proof.zip bundle."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from traceapi.bundle.manifest import Manifest, ManifestArtifact, ManifestStep
from traceapi.core.cas import CAS
from traceapi.core.hashing import canonical_json, sha256_bytes
from traceapi.core.toolchain import build_toolchain_lock_content, build_toolchain_lock_dict


def _cas_subpath(sha256: str) -> str:
    return f"objects/sha256/{sha256[:2]}/{sha256[2:4]}/{sha256}"


def export_proof_bundle(
    manifest: Manifest,
    cas: CAS,
    output_path: Path,
    include_toolchain_lock: bool = True,
) -> Path:
    """Create a .proof.zip bundle containing manifest, toolchain.lock, and all referenced objects."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    lock_sha256: str | None = None
    if include_toolchain_lock:
        lock_content = build_toolchain_lock_content().encode("utf-8")
        lock_sha256 = sha256_bytes(lock_content)
        cas.put(lock_content)
        toolchain_dict = build_toolchain_lock_dict()
        toolchain_dict["lock_sha256"] = lock_sha256
        manifest.toolchain = toolchain_dict

    with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
        manifest_json = canonical_json(manifest.model_dump(mode="json"))
        zf.writestr("manifest.json", manifest_json)

        if lock_sha256:
            zf.writestr("toolchain.lock", build_toolchain_lock_content())

        all_hashes: set[str] = set()
        if manifest.snapshot.get("raw_sha256"):
            all_hashes.add(manifest.snapshot["raw_sha256"])
        if manifest.snapshot.get("normalized_sha256"):
            all_hashes.add(manifest.snapshot["normalized_sha256"])
        for art in manifest.artifacts:
            all_hashes.add(art.sha256)
        for step in manifest.steps:
            if step.output_sha256:
                all_hashes.add(step.output_sha256)
            if step.logs_sha256:
                all_hashes.add(step.logs_sha256)
        if lock_sha256:
            all_hashes.add(lock_sha256)

        for h in all_hashes:
            data = cas.get(h)
            if data:
                zf.writestr(_cas_subpath(h), data)

        artifacts_index = [
            {"type": a.type, "sha256": a.sha256, "size_bytes": a.size_bytes, "path": a.cas_path}
            for a in manifest.artifacts
        ]
        zf.writestr("artifacts_index.json", canonical_json(artifacts_index))

    return output_path


def build_manifest_from_db(
    proof_id: str,
    proof_sha256: str,
    created_at: str,
    run_id: str,
    run_sha256: str,
    run_status: str,
    run_started_at: str,
    run_finished_at: str | None,
    snapshot_raw_sha256: str,
    snapshot_normalized_sha256: str | None,
    snapshot_captured_at: str,
    snapshot_fetch_meta: dict,
    pipeline_id: str,
    pipeline_version: int,
    pipeline_spec_sha256: str,
    steps: list[dict],
    artifacts: list[dict],
    source_url: str = "",
) -> Manifest:
    """Build a Manifest from DB records."""
    return Manifest(
        proof_id=proof_id,
        created_at=created_at,
        source=source_url,
        snapshot={
            "raw_sha256": snapshot_raw_sha256,
            "normalized_sha256": snapshot_normalized_sha256,
            "captured_at": snapshot_captured_at,
            "fetch_meta": snapshot_fetch_meta,
        },
        pipeline={
            "pipeline_id": pipeline_id,
            "version": pipeline_version,
            "spec_sha256": pipeline_spec_sha256,
        },
        run={
            "run_id": run_id,
            "run_sha256": run_sha256,
            "status": run_status,
            "started_at": run_started_at,
            "finished_at": run_finished_at,
        },
        steps=[
            ManifestStep(
                idx=s["idx"],
                name=s["step_name"],
                input_sha256=s.get("input_sha256"),
                output_sha256=s.get("output_sha256"),
                logs_sha256=s.get("logs_sha256"),
            )
            for s in steps
        ],
        artifacts=[
            ManifestArtifact(
                type=a["type"],
                sha256=a["sha256"],
                size_bytes=a["size_bytes"],
                cas_path=_cas_subpath(a["sha256"]),
            )
            for a in artifacts
        ],
        proof_sha256=proof_sha256,
    )
