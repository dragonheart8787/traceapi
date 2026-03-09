"""A3: Adaptive Concurrency Controller — auto-tune worker_concurrency from CPU/RAM/queue."""

from __future__ import annotations


def get_suggested_concurrency() -> dict:
    """Suggest worker_concurrency, pipeline_cpu_concurrency based on system and queue."""
    import multiprocessing
    cpu_count = multiprocessing.cpu_count()
    try:
        import psutil  # optional
        mem = psutil.virtual_memory()
        mem_gb = mem.total / (1024 ** 3)
    except ImportError:
        mem_gb = 8.0

    base = min(cpu_count, max(2, int(cpu_count * 0.75)))
    if mem_gb < 4:
        base = min(base, 2)
    elif mem_gb >= 16:
        base = min(base + 2, cpu_count * 2)

    return {
        "worker_concurrency": base,
        "pipeline_cpu_concurrency": max(1, base // 2),
        "playwright_pool_size": max(1, min(2, base // 4)),
        "reason": f"cpu={cpu_count} mem_gb={mem_gb:.1f}",
    }
