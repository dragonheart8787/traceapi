"""Pydantic schemas for Dataset endpoints."""

from __future__ import annotations

from pydantic import BaseModel, Field


class DatasetCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    slug: str = Field(..., pattern=r"^[a-z0-9][a-z0-9_-]*$", min_length=1, max_length=100)
    description: str | None = None


class DatasetUpdate(BaseModel):
    name: str | None = None
    description: str | None = None


class DatasetOut(BaseModel):
    id: str
    name: str
    slug: str
    description: str | None
    created_at: str
    updated_at: str
    binding: DatasetBindingOut | None = None


class DatasetBindingOut(BaseModel):
    source_id: str
    pipeline_id: str
    pipeline_version: int
    active: bool
    created_at: str


class DatasetBindRequest(BaseModel):
    source_id: str
    pipeline_id: str
    pipeline_version: int


DatasetOut.model_rebuild()
