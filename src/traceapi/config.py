"""Application configuration with sensible local defaults."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic_settings import BaseSettings


def _default_home() -> Path:
    env = os.environ.get("TRACEAPI_HOME")
    if env:
        return Path(env)
    return Path.cwd() / "traceapi_home"


class Settings(BaseSettings):
    model_config = {"env_prefix": "TRACEAPI_"}

    home: Path = _default_home()
    host: str = "127.0.0.1"
    port: int = 8787
    debug: bool = False

    # Worker
    worker_concurrency: int = 8
    worker_poll_interval: float = 1.0
    worker_lease_duration_s: int = 300
    worker_id: str = ""

    # Fetch limits
    fetch_timeout_ms: int = 30_000
    fetch_max_bytes: int = 20_000_000
    fetch_max_redirects: int = 3
    fetch_stream_chunk_size: int = 65_536

    # Run limits
    run_max_duration_ms: int = 120_000
    run_max_artifacts: int = 50
    run_max_bytes: int = 50_000_000
    run_default_max_retries: int = 3
    parse_max_rows: int = 100_000  # cap parsed rows to avoid memory blowup
    parse_stream_threshold: int = 1_000_000  # bytes above which use ijson streaming (1MB)
    diff_max_items_per_section: int = 5_000  # cap added/removed/modified in table diff output

    # Playwright
    playwright_enabled: bool = False
    playwright_concurrency: int = 1
    playwright_pool_size: int = 2  # fixed browser instances
    playwright_circuit_failures: int = 5  # failures before circuit open
    playwright_circuit_cooldown_s: float = 300.0

    # Storage
    storage_max_gb: float = 10.0
    storage_compress: bool = False
    storage_immutable: bool = False  # WORM: no deletes, append-only CAS
    storage_backend: str = "filesystem"  # filesystem | s3
    s3_endpoint_url: str = ""  # MinIO: http://localhost:9000
    s3_bucket: str = "traceapi-cas"
    s3_region: str = "us-east-1"
    s3_access_key: str = ""
    s3_secret_key: str = ""

    # Database: PostgreSQL for higher concurrency
    db_url_override: str = ""  # e.g. postgresql+asyncpg://user:pass@host/db
    db_pool_size: int = 20
    db_max_overflow: int = 10

    # HTTP client (fetch)
    httpx_max_connections: int = 100
    httpx_max_keepalive_connections: int = 20

    # Worker queue: Redis/Celery for distributed processing
    redis_url: str = ""  # e.g. redis://localhost:6379/0
    use_celery_worker: bool = False  # enqueue to Celery when redis_url set

    # Egress policy
    egress_domain_allowlist: str = ""
    egress_domain_denylist: str = ""

    # Per-host throttle (0 = disable rate limit)
    per_host_rpm: int = 60
    per_dataset_concurrency: int = 4

    # Backpressure / Admission control
    max_queue_depth: int = 200  # queued+leased cap
    admission_max_global: int = 300  # total queued+leased+running cap (platform-level)

    # Degraded mode strategy
    degraded_consecutive_throttle: int = 5  # skip schedule if last N runs all degraded

    # Pipeline segmentation (io / cpu worker pools)
    use_segmented_pipeline: bool = False
    pipeline_io_concurrency: int = 2
    pipeline_cpu_concurrency: int = 2

    @property
    def db_path(self) -> Path:
        return self.home / "db" / "metadata.sqlite"

    @property
    def db_url(self) -> str:
        if self.db_url_override:
            return self.db_url_override
        return f"sqlite+aiosqlite:///{self.db_path}"

    @property
    def is_postgres(self) -> bool:
        return "postgresql" in self.db_url

    @property
    def objects_dir(self) -> Path:
        return self.home / "objects" / "sha256"

    @property
    def bundles_dir(self) -> Path:
        return self.home / "bundles"

    @property
    def logs_dir(self) -> Path:
        return self.home / "logs"

    @property
    def keys_dir(self) -> Path:
        return self.home / "keys"

    def get_worker_id(self) -> str:
        if self.worker_id:
            return self.worker_id
        import secrets
        return f"worker_{secrets.token_hex(4)}"

    def get_domain_allowlist(self) -> set[str] | None:
        if not self.egress_domain_allowlist:
            return None
        return {d.strip().lower() for d in self.egress_domain_allowlist.split(",") if d.strip()}

    def get_domain_denylist(self) -> set[str]:
        if not self.egress_domain_denylist:
            return set()
        return {d.strip().lower() for d in self.egress_domain_denylist.split(",") if d.strip()}

    def ensure_dirs(self) -> None:
        for d in [
            self.home / "config",
            self.home / "db",
            self.objects_dir,
            self.bundles_dir / "exported",
            self.bundles_dir / "imported",
            self.logs_dir,
            self.keys_dir,
        ]:
            d.mkdir(parents=True, exist_ok=True)


settings = Settings()
