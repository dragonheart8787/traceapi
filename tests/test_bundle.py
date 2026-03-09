"""Tests for bundle export, import, and verify."""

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


def _make_manifest(cas: CAS) -> Manifest:
    data = b'[{"id":1,"name":"test"}]'
    digest = cas.put(data)

    snapshot_data = b"<html><body>Test</body></html>"
    snap_digest = cas.put(snapshot_data)

    return Manifest(
        proof_id="prf_test_001",
        created_at="2026-02-23T00:00:00Z",
        source="https://example.com/data",
        snapshot={
            "raw_sha256": snap_digest,
            "normalized_sha256": None,
            "captured_at": "2026-02-23T00:00:00Z",
            "fetch_meta": {"engine": "http", "status_code": 200},
        },
        pipeline={
            "pipeline_id": "pl_001",
            "version": 1,
            "spec_sha256": "a" * 64,
        },
        run={
            "run_id": "run_001",
            "run_sha256": "def456",
            "status": "success",
            "started_at": "2026-02-23T00:00:00Z",
            "finished_at": "2026-02-23T00:00:01Z",
        },
        steps=[
            ManifestStep(idx=0, name="fetch", output_sha256=snap_digest),
            ManifestStep(idx=1, name="output", output_sha256=digest),
        ],
        artifacts=[
            ManifestArtifact(
                type="json", sha256=digest,
                size_bytes=len(data),
                cas_path=f"objects/sha256/{digest[:2]}/{digest[2:4]}/{digest}",
            ),
        ],
        proof_sha256=sha256_bytes(b"proof_chain_fixture"),
    )


def test_export_creates_zip(cas):
    manifest = _make_manifest(cas)
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "test.proof.zip"
        result = export_proof_bundle(manifest, cas, out)
        assert result.exists()
        assert result.stat().st_size > 0


def test_verify_valid_bundle(cas):
    manifest = _make_manifest(cas)
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "test.proof.zip"
        export_proof_bundle(manifest, cas, out)
        result = verify_bundle_from_zip(out)
        assert result["verified"] is True


def test_verify_missing_file():
    result = verify_bundle_from_zip(Path("/nonexistent.proof.zip"))
    assert result["verified"] is False


def test_roundtrip_export_import(cas):
    from traceapi.bundle.import_ import import_proof_bundle

    manifest = _make_manifest(cas)
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "roundtrip.proof.zip"
        export_proof_bundle(manifest, cas, out)

        # Import into a fresh CAS
        cas2 = CAS(Path(tmp) / "cas2")
        imported_manifest, verified = import_proof_bundle(out, cas2)
        assert verified
        assert imported_manifest.proof_id == "prf_test_001"

        # Check objects were imported
        for art in imported_manifest.artifacts:
            assert cas2.exists(art.sha256)
