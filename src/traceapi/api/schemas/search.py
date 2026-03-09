"""Pydantic schemas for Search API."""

from __future__ import annotations

from pydantic import BaseModel


class SearchResultItem(BaseModel):
    proof_id: str
    run_id: str
    dataset_id: str
    dataset_slug: str
    status: str
    evidence_level: int
    created_at: str
    replay_status: str  # exact | compatible | not_reproducible | unknown


class SearchResponse(BaseModel):
    items: list[SearchResultItem]
    total: int
