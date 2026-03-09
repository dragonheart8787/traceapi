"""Celery tasks for distributed run processing."""

from __future__ import annotations

import asyncio
import logging

from traceapi.worker.celery_app import app

logger = logging.getLogger(__name__)


async def _run_task_async(run_id: str) -> None:
    """Lease and process a run (async). Called from Celery task."""
    from traceapi.store.db import init_db
    from traceapi.worker.executor import _process_run, _try_lease_run
    from traceapi.config import settings

    await init_db()
    worker_id = settings.get_worker_id()
    leased = await _try_lease_run(run_id, worker_id)
    if leased:
        await _process_run(run_id)
    else:
        logger.info("Run %s not leased (another worker may have it)", run_id)


@app.task(bind=True, max_retries=3)
def process_run_task(self, run_id: str) -> None:
    """Process a run (Celery task). Leases then executes. Requires TRACEAPI_REDIS_URL."""
    try:
        asyncio.run(_run_task_async(run_id))
    except Exception as exc:
        logger.warning("Celery task failed for run %s: %s", run_id, exc)
        raise
