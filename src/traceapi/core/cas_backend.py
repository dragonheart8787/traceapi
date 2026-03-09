"""CAS backends — filesystem (default) and S3/MinIO compatible storage."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol


class CASBackend(Protocol):
    """Protocol for CAS storage backends."""

    def put(self, data: bytes) -> str: ...
    def get(self, digest: str) -> bytes | None: ...
    def exists(self, digest: str) -> bool: ...
    def delete(self, digest: str) -> bool: ...
    @property
    def immutable(self) -> bool: ...


class MetricsCAS:
    """Wrapper that records CAS put/get for Prometheus metrics."""

    def __init__(self, backend: Any) -> None:
        self._backend = backend

    def put(self, data: bytes) -> str:
        try:
            from traceapi.core.metrics import record_cas_put
            record_cas_put()
        except Exception:
            pass
        return self._backend.put(data)

    def get(self, digest: str) -> bytes | None:
        try:
            from traceapi.core.metrics import record_cas_get
            record_cas_get()
        except Exception:
            pass
        return self._backend.get(digest)

    def exists(self, digest: str) -> bool:
        return self._backend.exists(digest)

    def delete(self, digest: str) -> bool:
        return self._backend.delete(digest)

    @property
    def root(self) -> Path | None:
        return getattr(self._backend, "root", None)

    @property
    def immutable(self) -> bool:
        return self._backend.immutable

    def __getattr__(self, name: str) -> Any:
        return getattr(self._backend, name)


def create_cas(root: Path | None = None, immutable: bool = False):
    """Create CAS instance: filesystem or S3 based on config. Wraps with metrics when enabled."""
    from traceapi.config import settings

    if settings.storage_backend == "s3" and settings.s3_bucket:
        try:
            from traceapi.core.cas_s3 import S3CAS
            backend = S3CAS(
                bucket=settings.s3_bucket,
                region=settings.s3_region,
                endpoint_url=settings.s3_endpoint_url or None,
                access_key=settings.s3_access_key or None,
                secret_key=settings.s3_secret_key or None,
                immutable=immutable,
            )
            return MetricsCAS(backend)
        except ImportError:
            pass
    from traceapi.core.cas import CAS
    root = root or settings.objects_dir
    backend = CAS(root, immutable=immutable)
    return MetricsCAS(backend)
