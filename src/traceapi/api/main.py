"""FastAPI application factory."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from traceapi import __version__
from traceapi.api.routes import (
    advanced, auto, autonomous, bundles, datasets, endorsements, health,
    pipelines, proofs, quick, runs, search as search_router, sources, webhooks,
)
from traceapi.store.db import close_db, init_db
from traceapi.ui.viewer import router as viewer_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    # Configure egress policy
    from traceapi.config import settings
    from traceapi.core.ssrf import configure_domain_policy
    configure_domain_policy(
        allowlist=settings.get_domain_allowlist(),
        denylist=settings.get_domain_denylist(),
    )
    yield
    await close_db()


def create_app() -> FastAPI:
    app = FastAPI(
        title="TraceAPI",
        description="Local-first Proof-based Time-Travel API",
        version=__version__,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health.router)
    app.include_router(datasets.router)
    app.include_router(sources.router)
    app.include_router(pipelines.router)
    app.include_router(runs.router)
    app.include_router(proofs.router)
    app.include_router(search_router.router)
    app.include_router(bundles.router)
    app.include_router(quick.router)
    app.include_router(auto.router)
    app.include_router(webhooks.router)
    app.include_router(webhooks.alerts_router)
    app.include_router(endorsements.router)
    app.include_router(advanced.router)
    app.include_router(autonomous.router)
    app.include_router(viewer_router)
    from traceapi.api.routes import url_monitor
    app.include_router(url_monitor.router)

    return app


app = create_app()
