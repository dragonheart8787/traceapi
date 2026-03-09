"""Database engine, session management, and initialization."""

from __future__ import annotations

import importlib.resources
from contextlib import asynccontextmanager
from typing import AsyncGenerator

import aiosqlite  # noqa: I001

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy import text

from traceapi.config import settings

_engine = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine():
    global _engine
    if _engine is None:
        kwargs = {"echo": settings.debug}
        if not settings.is_postgres:
            kwargs["connect_args"] = {"check_same_thread": False}
        else:
            kwargs["pool_size"] = settings.db_pool_size
            kwargs["max_overflow"] = settings.db_max_overflow
        _engine = create_async_engine(settings.db_url, **kwargs)
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _session_factory


@asynccontextmanager
async def get_session() -> AsyncGenerator[AsyncSession, None]:
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def _run_migrations(conn: aiosqlite.Connection) -> None:
    """Run migration SQL files if schema_version is below target."""
    await conn.execute(
        "INSERT OR IGNORE INTO schema_version (version, applied_at) VALUES (2, datetime('now'))"
    )
    cur = await conn.execute("SELECT max(version) FROM schema_version")
    row = await cur.fetchone()
    current = (row[0] or 2)

    migrations = [
        (3, "migrations/003_schemas_and_policy.sql"),
        (4, "migrations/004_toolchain_lock_on_proofs.sql"),
        (5, "migrations/005_webhooks_and_alerts.sql"),
        (6, "migrations/006_endorsements.sql"),
        (7, "migrations/007_ignore_rules.sql"),
        (8, "migrations/008_alert_feedback.sql"),
        (9, "migrations/009_audit_trail.sql"),
        (10, "migrations/010_fetch_cache_and_priority.sql"),
        (11, "migrations/011_step_cache.sql"),
        (12, "migrations/012_identities_transparency.sql"),
    ]
    for target_ver, path in migrations:
        if current >= target_ver:
            continue
        try:
            ref = importlib.resources.files("traceapi.store")
            full = ref.joinpath(path) if hasattr(ref, "joinpath") else ref / path
            sql = full.read_text(encoding="utf-8")
        except Exception:
            continue
        for stmt in [s.strip() for s in sql.split(";") if s.strip()]:
            try:
                await conn.execute(stmt)
            except aiosqlite.OperationalError as e:
                if "duplicate column" not in str(e).lower():
                    raise
        await conn.execute(
            "INSERT OR REPLACE INTO schema_version (version, applied_at) VALUES (?, datetime('now'))",
            (target_ver,),
        )
        current = target_ver


async def _run_migrations_postgres(engine) -> None:
    """Run migrations for PostgreSQL."""
    from sqlalchemy.ext.asyncio import AsyncConnection
    migrations = [
        (3, "migrations/003_schemas_and_policy.sql"),
        (4, "migrations/004_toolchain_lock_on_proofs.sql"),
        (5, "migrations/005_webhooks_and_alerts.sql"),
        (6, "migrations/006_endorsements.sql"),
        (7, "migrations/007_ignore_rules.sql"),
        (8, "migrations/008_alert_feedback.sql"),
        (9, "migrations/009_audit_trail.sql"),
        (10, "migrations/010_fetch_cache_and_priority.sql"),
        (11, "migrations/011_step_cache.sql"),
        (12, "migrations/012_identities_transparency.sql"),
    ]
    ref = importlib.resources.files("traceapi.store")
    async with engine.connect() as conn:
        r = await conn.execute(text("SELECT COALESCE(MAX(version), 2) FROM schema_version"))
        current = (await r.fetchone())[0]
        for target_ver, path in migrations:
            if current >= target_ver:
                continue
            try:
                full = ref / path
                sql = full.read_text(encoding="utf-8")
            except Exception:
                continue
            for stmt in [s.strip() for s in sql.split(";") if s.strip()]:
                pg_stmt = stmt.replace("INSERT OR IGNORE", "INSERT").replace(
                    "INSERT OR REPLACE", "INSERT"
                ).replace("datetime('now')", "CURRENT_TIMESTAMP")
                if "OR IGNORE" in pg_stmt or "OR REPLACE" in pg_stmt:
                    continue
                if "ADD COLUMN" in pg_stmt and "ALTER TABLE" in pg_stmt:
                    pg_stmt = pg_stmt.replace("INTEGER NOT NULL DEFAULT 0", "INTEGER DEFAULT 0")
                pg_stmt = pg_stmt.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
                try:
                    await conn.execute(text(pg_stmt))
                except Exception as e:
                    if "duplicate column" not in str(e).lower() and "already exists" not in str(e).lower():
                        raise
            await conn.execute(text(
                "INSERT INTO schema_version (version, applied_at) VALUES (:v, CURRENT_TIMESTAMP) "
                "ON CONFLICT (version) DO UPDATE SET applied_at = CURRENT_TIMESTAMP"
            ), {"v": target_ver})
            current = target_ver
        await conn.commit()


async def init_db() -> None:
    """Initialize the database with DDL and run migrations."""
    settings.ensure_dirs()

    if settings.is_postgres:
        engine = get_engine()
        ddl_path = importlib.resources.files("traceapi.store").joinpath("ddl_postgres.sql")
        ddl_text = ddl_path.read_text(encoding="utf-8")
        statements = [s.strip() for s in ddl_text.split(";") if s.strip()]
        async with engine.connect() as conn:
            for stmt in statements:
                if not stmt or stmt.startswith("--"):
                    continue
                try:
                    await conn.execute(text(stmt))
                except Exception as e:
                    if "already exists" not in str(e).lower():
                        raise
            await conn.commit()
        await _run_migrations_postgres(engine)
        async with engine.connect() as conn:
            try:
                await conn.execute(text("ALTER TABLE datasets ADD COLUMN schema_policy TEXT DEFAULT 'warn'"))
                await conn.commit()
            except Exception as e:
                if "duplicate column" not in str(e).lower():
                    raise
        return

    ddl_path = importlib.resources.files("traceapi.store").joinpath("ddl.sql")
    ddl_text = ddl_path.read_text(encoding="utf-8")
    statements = [s.strip() for s in ddl_text.split(";") if s.strip()]

    async with aiosqlite.connect(str(settings.db_path)) as conn:
        for stmt in statements:
            try:
                await conn.execute(stmt)
            except aiosqlite.OperationalError as e:
                if "duplicate column" not in str(e).lower():
                    raise
        await _run_migrations(conn)
        await conn.commit()

    async with aiosqlite.connect(str(settings.db_path)) as conn:
        try:
            await conn.execute("ALTER TABLE datasets ADD COLUMN schema_policy TEXT DEFAULT 'warn'")
            await conn.commit()
        except aiosqlite.OperationalError as e:
            if "duplicate column" not in str(e).lower():
                raise


async def close_db() -> None:
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _session_factory = None
