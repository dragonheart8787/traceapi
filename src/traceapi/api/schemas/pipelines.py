"""Pydantic schemas for Pipeline endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class PipelineCreate(BaseModel):
    pipeline_id: str | None = None
    name: str = Field(..., min_length=1, max_length=200)
    spec: dict[str, Any]


class PipelineVersionOut(BaseModel):
    id: str
    version: int
    name: str
    spec_sha256: str
    created_at: str


class PipelineDetailOut(BaseModel):
    id: str
    version: int
    name: str
    spec_json: dict[str, Any]
    spec_sha256: str
    created_at: str
