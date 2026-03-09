"""Pydantic schemas for Bundle endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class ExportResponse(BaseModel):
    bundle_path: str
    proof_id: str
    proof_sha256: str
    size_bytes: int


class ImportResponse(BaseModel):
    proof_id: str
    proof_sha256: str
    verified: bool
    message: str


class VerifyResponse(BaseModel):
    verified: bool
    proof_id: str | None = None
    proof_sha256: str | None = None
    details: dict[str, Any] = {}
