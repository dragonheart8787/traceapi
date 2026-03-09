"""Celery app for distributed run processing. Optional — enable with TRACEAPI_REDIS_URL + TRACEAPI_USE_CELERY_WORKER."""

from __future__ import annotations

import os

from celery import Celery

from traceapi.config import settings

redis_url = settings.redis_url or os.environ.get("TRACEAPI_REDIS_URL", "redis://localhost:6379/0")

app = Celery(
    "traceapi",
    broker=redis_url,
    backend=redis_url,
    include=["traceapi.worker.celery_tasks"],
)
app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_acks_late=True,
    worker_prefetch_multiplier=1,
)
