"""Golden bundle compatibility: verify schema versions and strict/lenient validation."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from traceapi.bundle.export import export_proof_bundle
from traceapi.bundle.manifest import Manifest, ManifestArtifact, ManifestStep
from traceapi.bundle.verify import verify_bundle_from_zip
from traceapi.core.cas import CAS
from traceapi.core.hashing import sha256_bytes


@pytest.fixture
def cas():
    with tempfile.TemporaryDirectory() as tmp:
        yield CAS(Path(tmp))


def _manifest_v1_0(cas: CAS) -> Manifest:
    """Minimal manifest compatible with schema 1.0."""
    data = b'[{"id":1}]'
    digest = cas.put(data)
    snap = cas.put(b"<html/>")
    return Manifest(
        bundle_format_version="1.0",
        schema_version="1.0",
        proof_id="prf_golden_10",
        created_at="2026-02-23T12:00:00Z",
        proof_sha256=sha256_bytes(b"golden_v1_0"),
        snapshot={"raw_sha256": snap, "captured_at": "2026-02-23T12:00:00Z", "fetch_meta": {}},
        pipeline={"pipeline_id": "pl_1", "version": 1, "spec_sha256": "a" * 64},
        run={"run_id": "run_1", "run_sha256": "b" * 64, "status": "success", "started_at": "", "finished_at": ""},
        steps=[
            ManifestStep(idx=0, name="fetch", input_sha256="", output_sha256=snap, logs_sha256=""),
            ManifestStep(idx=1, name="output", input_sha256=snap, output_sha256=digest, logs_sha256=""),
        ],
        artifacts=[
            ManifestArtifact(type="json", sha256=digest, size_bytes=len(data), cas_path=f"objects/sha256/{digest[:2]}/{digest[2:4]}/{digest}"),
        ],
    )


def test_golden_v1_0_lenient(cas):
    """Export a v1.0 bundle and verify with --lenient (default)."""
    manifest = _manifest_v1_0(cas)
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "golden_v1_0.proof.zip"
        export_proof_bundle(manifest, cas, out, include_toolchain_lock=False)
        result = verify_bundle_from_zip(out, mode="lenient", schema_version="1.0")
        assert result["verified"] is True, result.get("errors")


def test_golden_v1_0_strict(cas):
    """Export a v1.0 bundle and verify with --strict schema 1.0."""
    manifest = _manifest_v1_0(cas)
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "golden_v1_0.proof.zip"
        export_proof_bundle(manifest, cas, out, include_toolchain_lock=False)
        result = verify_bundle_from_zip(out, mode="strict", schema_version="1.0")
        assert result["verified"] is True, result.get("errors")


def test_golden_v1_1_has_evidence_level(cas):
    """v1.1 manifest with evidence_level and base_proof_sha256 passes lenient."""
    manifest = _manifest_v1_0(cas)
    manifest.schema_version = "1.1"
    manifest.bundle_format_version = "1.1"
    manifest.evidence_level = 2
    manifest.base_proof_sha256 = "c" * 64
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "golden_v1_1.proof.zip"
        export_proof_bundle(manifest, cas, out, include_toolchain_lock=False)
        result = verify_bundle_from_zip(out, mode="lenient", schema_version="1.1")
        assert result["verified"] is True
