"""Health check and diagnostics endpoints."""

from __future__ import annotations

import sys
from datetime import datetime, timezone

from fastapi import APIRouter
from fastapi.responses import Response
from sqlalchemy import func, select, text

from traceapi import __version__
from traceapi.api.deps import CasDep, DbDep
from traceapi.config import settings
from traceapi.store.models import Artifact, Proof, Run
from traceapi.worker.storage_gc import get_storage_usage

router = APIRouter(tags=["health"])


@router.get("/health")
async def health_check(db: DbDep, cas: CasDep) -> dict:
    """Extended health check with subsystem status."""
    health = {
        "status": "ok",
        "version": __version__,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "python_version": sys.version,
    }

    # DB check
    try:
        await db.execute(text("SELECT 1"))
        health["db"] = "ok"
    except Exception as e:
        health["db"] = f"error: {e}"
        health["status"] = "degraded"

    # CAS check
    try:
        if settings.storage_backend == "s3":
            health["cas"] = "ok"  # S3 backend selected; actual check via storage usage
        else:
            objects_dir = settings.objects_dir
            health["cas"] = "ok" if objects_dir.exists() else "missing"
    except Exception as e:
        health["cas"] = f"error: {e}"

    # Queue depth
    try:
        result = await db.execute(
            select(func.count()).select_from(Run).where(Run.status.in_(["queued", "leased", "running"]))
        )
        health["queue_depth"] = result.scalar() or 0
    except Exception:
        health["queue_depth"] = -1

    # Playwright
    try:
        import playwright  # noqa: F401
        health["playwright"] = "available"
    except ImportError:
        health["playwright"] = "not_installed"

    # Redis (when configured)
    if settings.redis_url:
        try:
            from redis import Redis
            r = Redis.from_url(settings.redis_url, decode_responses=True)
            r.ping()
            health["redis"] = "ok"
        except ImportError:
            health["redis"] = "install traceapi[redis]"
        except Exception as e:
            health["redis"] = f"error: {str(e)[:80]}"
            health["status"] = "degraded"
    else:
        health["redis"] = "not_configured"

    # Worker mode
    health["worker_mode"] = "celery" if settings.use_celery_worker else "in_process"

    # Storage
    try:
        usage = get_storage_usage(cas)
        health["storage"] = usage
    except Exception:
        health["storage"] = "error"

    # Totals
    try:
        runs_total = await db.execute(select(func.count()).select_from(Run))
        proofs_total = await db.execute(select(func.count()).select_from(Proof))
        health["total_runs"] = runs_total.scalar() or 0
        health["total_proofs"] = proofs_total.scalar() or 0
    except Exception:
        pass

    # Update Prometheus queue depth gauge when metrics enabled
    try:
        from traceapi.core.metrics import set_queue_depth, is_enabled
        if is_enabled() and "queue_depth" in health:
            set_queue_depth(health["queue_depth"])
    except Exception:
        pass

    return health


@router.get("/metrics")
async def prometheus_metrics() -> Response:
    """Prometheus metrics. Requires pip install traceapi[metrics]."""
    from traceapi.core.metrics import generate_metrics, get_content_type
    body = generate_metrics()
    return Response(content=body, media_type=get_content_type())
