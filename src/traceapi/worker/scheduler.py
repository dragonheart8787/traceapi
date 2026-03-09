"""Scheduler — cron-based dataset run triggering. Uses Redis lock when redis_url set (single leader)."""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timezone, timedelta

from sqlalchemy import func, select

from traceapi.config import settings
from traceapi.core.ids import run_id as gen_run_id
from traceapi.store.db import get_session, init_db
from traceapi.store.models import Dataset, DatasetBinding, Run, Schedule

logger = logging.getLogger(__name__)

SCHEDULER_LOCK_KEY = "traceapi:scheduler:lock"
SCHEDULER_LOCK_TTL = 90


async def _acquire_scheduler_lock() -> bool:
    """Acquire Redis distributed lock. Returns True if we are the leader."""
    if not settings.redis_url:
        return True
    try:
        import redis.asyncio as redis
        client = redis.from_url(settings.redis_url, decode_responses=True)
        acquired = await client.set(SCHEDULER_LOCK_KEY, "1", nx=True, ex=SCHEDULER_LOCK_TTL)
        await client.aclose()
        return bool(acquired)
    except ImportError:
        return True
    except Exception as e:
        logger.warning("Scheduler lock acquire failed: %s", e)
        return True


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_simple_cron(expr: str) -> dict:
    """Parse a simplified cron: 'every Xm' | 'every Xh' | '*/X * * * *' (minute field only)."""
    expr = expr.strip().lower()
    match = re.match(r"every\s+(\d+)\s*(m|min|h|hour|d|day)s?", expr)
    if match:
        val, unit = int(match.group(1)), match.group(2)
        if unit in ("m", "min"):
            return {"interval_minutes": val}
        if unit in ("h", "hour"):
            return {"interval_minutes": val * 60}
        if unit in ("d", "day"):
            return {"interval_minutes": val * 1440}

    match = re.match(r"\*/(\d+)\s", expr)
    if match:
        return {"interval_minutes": int(match.group(1))}

    return {"interval_minutes": 60}


def _compute_next_run(schedule: Schedule) -> str:
    cron_info = _parse_simple_cron(schedule.cron_expr)
    interval = timedelta(minutes=cron_info["interval_minutes"])
    base = datetime.now(timezone.utc)
    if schedule.last_run_at:
        try:
            base = datetime.fromisoformat(schedule.last_run_at)
        except Exception:
            pass
    return (base + interval).isoformat()


async def _trigger_scheduled_run(schedule: Schedule) -> str | None:
    """Create a queued run for a scheduled dataset. Respects admission control."""
    async with get_session() as db:
        binding_result = await db.execute(
            select(DatasetBinding).where(DatasetBinding.dataset_id == schedule.dataset_id)
        )
        binding = binding_result.scalar_one_or_none()
        if not binding:
            logger.warning("Schedule %s: dataset %s has no binding", schedule.id, schedule.dataset_id)
            return None

        global_count = await db.execute(
            select(func.count()).select_from(Run).where(
                Run.status.in_(["queued", "leased", "running"])
            )
        )
        if (global_count.scalar() or 0) >= settings.admission_max_global:
            logger.info("Scheduler: admission full, skipping %s", schedule.dataset_id)
            return None

        ds_count = await db.execute(
            select(func.count()).select_from(Run).where(
                Run.dataset_id == schedule.dataset_id,
                Run.status.in_(["queued", "leased", "running"]),
            )
        )
        if (ds_count.scalar() or 0) >= settings.per_dataset_concurrency:
            return None

        # Degraded throttle: skip if last N runs all degraded
        throttle = getattr(settings, "degraded_consecutive_throttle", 0)
        if throttle > 0:
            recent_result = await db.execute(
                select(Run.status)
                .where(Run.dataset_id == schedule.dataset_id)
                .order_by(Run.started_at.desc())
                .limit(throttle)
            )
            statuses = list(recent_result.scalars().all())
            if len(statuses) >= throttle and all(s == "degraded" for s in statuses):
                logger.info("Scheduler: dataset %s throttled (consecutive degraded)", schedule.dataset_id)
                return None

        from traceapi.core.incident import get_incident_status
        ds = await db.get(Dataset, schedule.dataset_id)
        inc = get_incident_status(ds) if ds else {}
        priority = 4 if inc.get("incident_mode") else 3
        rid = gen_run_id()
        now = _now_iso()
        run = Run(
            id=rid,
            dataset_id=schedule.dataset_id,
            pipeline_id=binding.pipeline_id,
            pipeline_version=binding.pipeline_version,
            status="queued",
            started_at=now,
            priority=priority,
            trigger_source="incident" if meta.get("incident_mode") else "scheduled",
        )
        db.add(run)

        sched = await db.get(Schedule, schedule.id)
        if sched:
            sched.last_run_at = now
            sched.next_run_at = _compute_next_run(sched)

        logger.info("Scheduled run %s for dataset %s (schedule %s)", rid, schedule.dataset_id, schedule.id)

        if settings.use_celery_worker and settings.redis_url:
            try:
                from traceapi.worker.celery_tasks import process_run_task
                process_run_task.delay(rid)
            except Exception as e:
                logger.warning("Celery enqueue failed (run %s): %s", rid, e)

        return rid


async def scheduler_loop() -> None:
    """Check for due schedules and trigger runs. With Redis, only one instance runs (leader)."""
    await init_db()
    logger.info("Scheduler started (Redis lock: %s)", "enabled" if settings.redis_url else "disabled")

    while True:
        try:
            if not await _acquire_scheduler_lock():
                await asyncio.sleep(30)
                continue

            now = _now_iso()
            async with get_session() as db:
                result = await db.execute(
                    select(Schedule).where(
                        Schedule.enabled == 1,
                        Schedule.next_run_at <= now,
                    ).order_by(Schedule.next_run_at)
                )
                due_schedules = result.scalars().all()

            for sched in due_schedules:
                await _trigger_scheduled_run(sched)

            # Adaptive scheduling: periodically adjust intervals
            try:
                from traceapi.core.adaptive_schedule import apply_adaptive_schedule
                async with get_session() as db:
                    all_sched_result = await db.execute(
                        select(Schedule).where(Schedule.enabled == 1)
                    )
                    for s in all_sched_result.scalars().all():
                        await apply_adaptive_schedule(db, s.dataset_id)
            except Exception:
                logger.debug("Adaptive scheduling pass skipped", exc_info=True)

            await asyncio.sleep(30)

        except Exception:
            logger.error("Scheduler loop error", exc_info=True)
            await asyncio.sleep(60)
