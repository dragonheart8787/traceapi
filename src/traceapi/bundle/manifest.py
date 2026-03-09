"""Proof bundle manifest schema and builder."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from traceapi import __version__


class ManifestArtifact(BaseModel):
    type: str
    sha256: str
    size_bytes: int
    cas_path: str


class ManifestStep(BaseModel):
    idx: int
    name: str
    input_sha256: str | None = None
    output_sha256: str | None = None
    logs_sha256: str | None = None


class Manifest(BaseModel):
    bundle_format_version: str = "1.0"
    schema_version: str = "1.0"
    proof_id: str
    created_at: str
    source: str = ""
    base_proof_sha256: str | None = None
    evidence_level: int = 2
    snapshot: dict[str, Any] = Field(default_factory=dict)
    pipeline: dict[str, Any] = Field(default_factory=dict)
    run: dict[str, Any] = Field(default_factory=dict)
    steps: list[ManifestStep] = Field(default_factory=list)
    artifacts: list[ManifestArtifact] = Field(default_factory=list)
    diffs: list[dict[str, Any]] = Field(default_factory=list)
    toolchain: dict[str, Any] = Field(default_factory=lambda: {"traceapi_version": __version__})
    proof_sha256: str = ""
