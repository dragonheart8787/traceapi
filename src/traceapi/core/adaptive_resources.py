"""Adaptive Resource Management — dynamic timeout/concurrency per source.

  - Fast sources → higher concurrency, shorter timeout
  - Slow/unstable sources → lower concurrency, longer timeout
  - Per-dataset or per-source tuning stored in metadata
"""

from __future__ import annotations

from typing import Any


DEFAULT_TIMEOUT_MS = 30_000
DEFAULT_CONCURRENCY = 2
FAST_SOURCE_TIMEOUT_MS = 15_000
SLOW_SOURCE_TIMEOUT_MS = 60_000


async def get_adaptive_resource_hints(
    db: Any,
    dataset_id: str,
) -> dict[str, Any]:
    """Compute recommended timeout and concurrency for a dataset's source."""
    from traceapi.core.source_reliability import compute_source_reliability

    rel = await compute_source_reliability(db, dataset_id)
    avg_ms = rel.get("avg_response_ms", 0)
    success_rate = rel.get("success_rate", 1.0)
    total_runs = rel.get("total_runs", 0)

    if total_runs < 5:
        return {
            "dataset_id": dataset_id,
            "timeout_ms": DEFAULT_TIMEOUT_MS,
            "concurrency": DEFAULT_CONCURRENCY,
            "reason": "insufficient_data",
        }

    if avg_ms < 2000 and success_rate >= 0.9:
        timeout_ms = FAST_SOURCE_TIMEOUT_MS
        concurrency = 4
        reason = "fast_stable_source"
    elif avg_ms > 10000 or success_rate < 0.7:
        timeout_ms = SLOW_SOURCE_TIMEOUT_MS
        concurrency = 1
        reason = "slow_or_unstable"
    else:
        timeout_ms = max(FAST_SOURCE_TIMEOUT_MS, min(SLOW_SOURCE_TIMEOUT_MS, int(avg_ms * 3)))
        concurrency = 2
        reason = "moderate"

    return {
        "dataset_id": dataset_id,
        "timeout_ms": timeout_ms,
        "concurrency": concurrency,
        "reason": reason,
        "avg_response_ms": avg_ms,
        "success_rate": success_rate,
    }
