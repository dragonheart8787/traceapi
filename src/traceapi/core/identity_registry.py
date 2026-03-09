"""D1: Identity Registry — key bound to org/name/role, rotation, revocation."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _identity_id() -> str:
    import secrets
    return f"id_{secrets.token_hex(8)}"


async def register_identity(
    db: Any,
    public_key: str,
    org: str | None = None,
    name: str | None = None,
    role: str | None = None,
) -> str:
    """Register a key with org/name/role metadata."""
    from traceapi.store.models import Identity

    # Check if key exists
    from sqlalchemy import select
    r = await db.execute(select(Identity).where(Identity.public_key == public_key))
    existing = r.scalar_one_or_none()
    now = _now_iso()
    if existing:
        existing.org = org
        existing.name = name
        existing.role = role
        existing.updated_at = now
        return existing.id

    uid = _identity_id()
    db.add(Identity(
        id=uid,
        public_key=public_key,
        org=org,
        name=name,
        role=role,
        created_at=now,
        updated_at=now,
    ))
    return uid


async def get_identity(db: Any, public_key: str) -> dict[str, Any] | None:
    """Get identity metadata for a key."""
    from traceapi.store.models import Identity
    from sqlalchemy import select

    r = await db.execute(select(Identity).where(Identity.public_key == public_key))
    row = r.scalar_one_or_none()
    if not row or row.revoked_at:
        return None
    return {
        "id": row.id,
        "public_key": row.public_key,
        "org": row.org,
        "name": row.name,
        "role": row.role,
        "created_at": row.created_at,
    }


async def revoke_identity(db: Any, public_key: str) -> bool:
    """Revoke a key (soft delete)."""
    from traceapi.store.models import Identity
    from sqlalchemy import select

    r = await db.execute(select(Identity).where(Identity.public_key == public_key))
    row = r.scalar_one_or_none()
    if not row:
        return False
    row.revoked_at = _now_iso()
    row.updated_at = _now_iso()
    return True
