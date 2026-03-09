"""API dependency injection — auth, db session, CAS, rate limiting."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from traceapi.config import settings
from traceapi.core.hashing import sha256_str
from traceapi.store.db import get_session_factory
from traceapi.store.models import ApiKey


async def get_db() -> AsyncSession:  # type: ignore[misc]
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def get_cas():
    from traceapi.core.cas_backend import create_cas
    return create_cas(immutable=settings.storage_immutable)


async def get_current_api_key(
    authorization: Annotated[str | None, Header()] = None,
    db: AsyncSession = Depends(get_db),
) -> ApiKey | None:
    """Extract and validate API key from Authorization header.

    Returns None if no key is configured (bootstrap mode).
    """
    if authorization is None:
        # Check if any API keys exist; if not, allow unauthenticated access (bootstrap)
        result = await db.execute(select(ApiKey).limit(1))
        if result.scalar_one_or_none() is None:
            return None
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization header",
        )

    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Authorization header format. Use: Bearer <key>",
        )

    key_hash = sha256_str(token)
    result = await db.execute(
        select(ApiKey).where(ApiKey.key_hash == key_hash, ApiKey.revoked_at.is_(None))
    )
    api_key = result.scalar_one_or_none()
    if api_key is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or revoked API key",
        )
    return api_key


DbDep = Annotated[AsyncSession, Depends(get_db)]
CasDep = Annotated[object, Depends(get_cas)]
AuthDep = Annotated[ApiKey | None, Depends(get_current_api_key)]
