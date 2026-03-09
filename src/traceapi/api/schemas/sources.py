"""Pydantic schemas for Source endpoints."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class SourceCreate(BaseModel):
    type: Literal["http_url", "api", "upload", "webhook"]
    config: dict[str, Any] = Field(..., description="Source configuration (url, headers, etc.)")


class SourceOut(BaseModel):
    id: str
    type: str
    config_json: dict[str, Any]
    created_at: str
