"""Shared test fixtures."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

os.environ["TRACEAPI_HOME"] = str(Path(tempfile.mkdtemp()) / "traceapi_test")

from traceapi.api.main import create_app  # noqa: E402
from traceapi.config import settings  # noqa: E402
from traceapi.core.cas import CAS  # noqa: E402
from traceapi.store.db import init_db, close_db  # noqa: E402


@pytest_asyncio.fixture
async def app():
    application = create_app()
    async with application.router.lifespan_context(application):
        yield application
    await close_db()


@pytest_asyncio.fixture
async def client(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.fixture
def cas():
    return CAS(settings.objects_dir)
