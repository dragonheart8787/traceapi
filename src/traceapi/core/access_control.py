"""Access Control — role-based permissions for multi-tenant use.

Roles:
  - admin:  full access to everything
  - editor: can create/modify datasets, runs, pipelines; cannot manage API keys
  - viewer: read-only access to proofs, datasets, search; cannot trigger runs or modify

Scopes are stored as JSON array in api_keys.scopes.
This module provides helpers to check permissions.
"""

from __future__ import annotations

import json
from typing import Any

ROLE_SCOPES: dict[str, list[str]] = {
    "admin": [
        "datasets:read", "datasets:write", "datasets:delete",
        "runs:read", "runs:write",
        "proofs:read", "proofs:write",
        "bundles:read", "bundles:write",
        "webhooks:read", "webhooks:write",
        "alerts:read", "alerts:write",
        "admin:keys", "admin:compliance",
    ],
    "editor": [
        "datasets:read", "datasets:write",
        "runs:read", "runs:write",
        "proofs:read", "proofs:write",
        "bundles:read", "bundles:write",
        "webhooks:read", "webhooks:write",
        "alerts:read", "alerts:write",
    ],
    "viewer": [
        "datasets:read",
        "runs:read",
        "proofs:read",
        "bundles:read",
        "alerts:read",
    ],
}


def get_scopes(api_key: Any | None) -> set[str]:
    """Extract scopes from an API key object (or return admin scopes if None / bootstrap)."""
    if api_key is None:
        return set(ROLE_SCOPES["admin"])
    try:
        scopes = json.loads(api_key.scopes)
        return set(scopes)
    except Exception:
        return set()


def has_scope(api_key: Any | None, required: str) -> bool:
    """Check if the API key has a specific scope."""
    return required in get_scopes(api_key)


def require_scope(api_key: Any | None, required: str) -> None:
    """Raise if scope is missing."""
    if not has_scope(api_key, required):
        from fastapi import HTTPException, status
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Missing required scope: {required}",
        )


def scopes_for_role(role: str) -> list[str]:
    """Get the list of scopes for a predefined role."""
    return ROLE_SCOPES.get(role, ROLE_SCOPES["viewer"])


def get_role(api_key: Any | None) -> str:
    """Infer the role from an API key's scopes."""
    if api_key is None:
        return "admin"
    scopes = get_scopes(api_key)
    if "admin:keys" in scopes:
        return "admin"
    if "datasets:write" in scopes:
        return "editor"
    return "viewer"
