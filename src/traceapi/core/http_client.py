"""Shared HTTP client for connection reuse across fetch operations."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from traceapi.config import settings

logger = logging.getLogger(__name__)

_client: httpx.AsyncClient | None = None


def get_httpx_client() -> httpx.AsyncClient:
    """Get or create shared async HTTP client. Reuses connections across fetches."""
    global _client
    if _client is None:
        limits = httpx.Limits(
            max_connections=settings.httpx_max_connections,
            max_keepalive_connections=settings.httpx_max_keepalive_connections,
            keepalive_expiry=30.0,
        )
        _client = httpx.AsyncClient(limits=limits)
        logger.debug("Initialized shared httpx client")
    return _client


async def close_httpx_client() -> None:
    """Close shared HTTP client. Call on worker/shutdown if needed."""
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None
        logger.debug("Closed shared httpx client")
