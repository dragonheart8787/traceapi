"""Pydantic schemas for Proof endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class ProofOut(BaseModel):
    id: str
    run_id: str
    snapshot_id: str
    proof_sha256: str
    visibility: str
    created_at: str
    run_sha256: str | None = None
    pipeline_spec_sha256: str | None = None
    snapshot_raw_sha256: str | None = None
    artifacts: list[ProofArtifact] = []


class ProofArtifact(BaseModel):
    id: str
    type: str
    sha256: str
    size_bytes: int


class ReplayRequest(BaseModel):
    pass  # no body needed; replays from the same snapshot


class ReplayResponse(BaseModel):
    new_proof_id: str
    new_run_id: str
    new_proof_sha256: str
    match_original: bool


ProofOut.model_rebuild()
