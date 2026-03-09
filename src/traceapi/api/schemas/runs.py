"""Pydantic schemas for Run endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class RunTrigger(BaseModel):
    force_snapshot: bool = True


class RunOut(BaseModel):
    id: str
    dataset_id: str
    pipeline_id: str
    pipeline_version: int
    snapshot_id: str | None
    status: str
    started_at: str
    finished_at: str | None
    error_code: str | None
    error_detail: str | None
    run_sha256: str | None
    proof_id: str | None = None
    proof_sha256: str | None = None
    retry_count: int = 0
    parent_proof_id: str | None = None


class RunStepOut(BaseModel):
    idx: int
    step_name: str
    input_sha256: str | None
    output_sha256: str | None
    status: str
    started_at: str
    finished_at: str | None
    duration_ms: int | None = None
    bytes_processed: int | None = None


class ArtifactOut(BaseModel):
    id: str
    type: str
    sha256: str
    size_bytes: int
    created_at: str


class RunDetailOut(RunOut):
    steps: list[RunStepOut] = []
    artifacts: list[ArtifactOut] = []


class DataResponse(BaseModel):
    data: Any
    proof_id: str | None = None
    proof_sha256: str | None = None
    snapshot_raw_sha256: str | None = None
    pipeline_spec_sha256: str | None = None
    run_id: str | None = None


class DiffResponse(BaseModel):
    diff: Any
    diff_type: str
    from_run_id: str
    to_run_id: str
    proof_id: str | None = None
    proof_sha256: str | None = None
