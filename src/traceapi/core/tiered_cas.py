"""E1: Tiered Storage — hot (SSD) → cold (S3), policy-driven migration."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol


class CASHotCold(Protocol):
    """Protocol for CAS that supports hot/cold tiers."""

    def put(self, data: bytes) -> str: ...
    def get(self, digest: str) -> bytes | None: ...
    def exists(self, digest: str) -> bool: ...
    def delete(self, digest: str) -> bool: ...


class TieredCAS:
    """E1: Two-tier CAS. Hot tier (local SSD) for recent; cold tier (S3) for older objects.

    On get: try hot first, then cold. On put: always hot.
    Migration policy (e.g. StoragePolicy) drives move to cold after N days.
    """

    def __init__(self, hot: Any, cold: Any) -> None:
        self.hot = hot
        self.cold = cold

    def put(self, data: bytes) -> str:
        """Store in hot tier."""
        return self.hot.put(data)

    def get(self, digest: str) -> bytes | None:
        """Try hot first, then cold. Promote from cold to hot on read."""
        data = self.hot.get(digest)
        if data is not None:
            return data
        data = self.cold.get(digest)
        if data is not None:
            self.hot.put(data)
            return data
        return None

    def exists(self, digest: str) -> bool:
        return self.hot.exists(digest) or self.cold.exists(digest)

    def delete(self, digest: str) -> bool:
        ok = self.hot.delete(digest)
        ok2 = self.cold.delete(digest)
        return ok or ok2


def create_tiered_cas(hot_root: Path | None = None, cold_s3_config: dict | None = None) -> TieredCAS:
    """Create tiered CAS from config. If cold_s3_config is None, cold tier is no-op passthrough."""
    from traceapi.core.cas import CAS
    from traceapi.core.cas_backend import create_cas
    from traceapi.config import settings

    hot = CAS(hot_root or settings.objects_dir, immutable=False)
    if cold_s3_config and cold_s3_config.get("bucket"):
        try:
            from traceapi.core.cas_s3 import S3CAS
            cold = S3CAS(
                bucket=cold_s3_config["bucket"],
                region=cold_s3_config.get("region", "us-east-1"),
                endpoint_url=cold_s3_config.get("endpoint_url"),
                access_key=cold_s3_config.get("access_key"),
                secret_key=cold_s3_config.get("secret_key"),
                immutable=False,
            )
        except ImportError:
            cold = hot
    else:
        cold = hot
    return TieredCAS(hot, cold)
