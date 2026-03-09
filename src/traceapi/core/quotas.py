"""Local quota and rate-limit enforcement."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class QuotaLimits:
    max_runs_per_day: int = 500
    max_bytes_per_run: int = 50_000_000
    max_duration_per_run_ms: int = 120_000
    max_artifacts_per_run: int = 50
    max_total_storage_gb: float = 10.0


DEFAULT_QUOTAS = QuotaLimits()


class QuotaExceeded(Exception):
    def __init__(self, resource: str, limit: int, current: int):
        self.resource = resource
        self.limit = limit
        self.current = current
        super().__init__(f"Quota exceeded for {resource}: {current}/{limit}")
