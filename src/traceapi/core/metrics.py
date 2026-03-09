"""Prometheus metrics for TraceAPI. Optional — enable with pip install traceapi[metrics]."""

from __future__ import annotations

_metrics_enabled = False
_metrics_import_failed = False
_counter_runs_total = None
_histogram_run_duration = None
_counter_fetches_total = None
_histogram_fetch_duration = None
_gauge_queue_depth = None
_counter_cas_puts = None
_counter_cas_gets = None


def _ensure_metrics() -> bool:
    global _metrics_enabled, _metrics_import_failed, _counter_runs_total, _histogram_run_duration
    global _counter_fetches_total, _histogram_fetch_duration, _gauge_queue_depth
    global _counter_cas_puts, _counter_cas_gets
    if _metrics_import_failed:
        return False
    if _metrics_enabled and _counter_runs_total is not None:
        return True
    try:
        from prometheus_client import Counter, Histogram, Gauge
        _counter_runs_total = Counter(
            "traceapi_runs_total",
            "Total pipeline runs",
            ["status"],  # success, failed, degraded
        )
        _histogram_run_duration = Histogram(
            "traceapi_run_duration_seconds",
            "Pipeline run duration",
            buckets=[0.5, 1, 2, 5, 10, 30, 60, 120],
        )
        _counter_fetches_total = Counter(
            "traceapi_fetches_total",
            "Total HTTP fetches",
            ["status"],  # ok, error
        )
        _histogram_fetch_duration = Histogram(
            "traceapi_fetch_duration_seconds",
            "Fetch duration",
            buckets=[0.1, 0.5, 1, 2, 5, 10, 30],
        )
        _gauge_queue_depth = Gauge(
            "traceapi_queue_depth",
            "Queued + leased runs count",
        )
        _counter_cas_puts = Counter("traceapi_cas_puts_total", "CAS put operations")
        _counter_cas_gets = Counter("traceapi_cas_gets_total", "CAS get operations")
        _metrics_enabled = True
        return True
    except ImportError:
        _metrics_import_failed = True
        return False


def record_run(status: str, duration_seconds: float) -> None:
    if not _ensure_metrics():
        return
    _counter_runs_total.labels(status=status).inc()
    _histogram_run_duration.observe(duration_seconds)


def record_fetch(status: str, duration_seconds: float) -> None:
    if not _ensure_metrics():
        return
    _counter_fetches_total.labels(status=status).inc()
    _histogram_fetch_duration.observe(duration_seconds)


def set_queue_depth(depth: int) -> None:
    if not _ensure_metrics():
        return
    _gauge_queue_depth.set(depth)


def record_cas_put() -> None:
    if not _ensure_metrics():
        return
    _counter_cas_puts.inc()


def record_cas_get() -> None:
    if not _ensure_metrics():
        return
    _counter_cas_gets.inc()


def is_enabled() -> bool:
    return _ensure_metrics()


def generate_metrics() -> bytes:
    """Generate Prometheus text format. Returns empty bytes if metrics disabled."""
    if not _ensure_metrics():
        return b""
    from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
    return generate_latest()


def get_content_type() -> str:
    if not _ensure_metrics():
        return "text/plain"
    try:
        from prometheus_client import CONTENT_TYPE_LATEST
        return CONTENT_TYPE_LATEST
    except ImportError:
        return "text/plain; charset=utf-8"
