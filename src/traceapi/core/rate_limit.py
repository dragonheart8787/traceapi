"""Per-host rate limiting for fetch — enforces per_host_rpm. Redis-backed when redis_url is set."""

from __future__ import annotations

import asyncio
import time
from collections import deque
from urllib.parse import urlparse

_limiter: "HostRateLimiter | RedisHostRateLimiter | None" = None


def _host_from_url(url: str) -> str:
    try:
        p = urlparse(url)
        return p.netloc or p.path.split("/")[0] or "unknown"
    except Exception:
        return "unknown"


class HostRateLimiter:
    """In-memory sliding-window RPM limiter per host."""

    def __init__(self, rpm: int) -> None:
        self.rpm = rpm
        self._host_timestamps: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()

    async def acquire(self, url: str) -> None:
        if self.rpm <= 0:
            return
        host = _host_from_url(url)
        while True:
            now = time.monotonic()
            window_start = now - 60.0
            async with self._lock:
                if host not in self._host_timestamps:
                    self._host_timestamps[host] = deque()
                ts_deque = self._host_timestamps[host]
                while ts_deque and ts_deque[0] < window_start:
                    ts_deque.popleft()
                if len(ts_deque) < self.rpm:
                    ts_deque.append(time.monotonic())
                    return
                sleep_for = ts_deque[0] + 60.0 - time.monotonic()
            if sleep_for > 0:
                await asyncio.sleep(min(sleep_for, 60.0))


class RedisHostRateLimiter:
    """Redis-backed sliding-window RPM limiter. Shared across all workers."""

    def __init__(self, rpm: int, redis_url: str, key_prefix: str = "traceapi:rpm:") -> None:
        self.rpm = rpm
        self.redis_url = redis_url
        self.key_prefix = key_prefix
        self._client = None

    def _get_client(self):
        import redis.asyncio as redis
        if self._client is None:
            self._client = redis.from_url(self.redis_url, decode_responses=True)
        return self._client

    async def acquire(self, url: str) -> None:
        if self.rpm <= 0:
            return
        host = _host_from_url(url)
        key = f"{self.key_prefix}{host}"
        client = self._get_client()
        now = time.time()
        window_start = now - 60.0

        while True:
            pipe = client.pipeline()
            pipe.zremrangebyscore(key, 0, window_start)
            pipe.zcard(key)
            results = await pipe.execute()
            count = results[1]
            if count < self.rpm:
                await client.zadd(key, {str(now): now})
                await client.expire(key, 120)
                return
            oldest = await client.zrange(key, 0, 0, withscores=True)
            sleep_for = 60.0
            if oldest:
                sleep_for = oldest[0][1] + 60.0 - time.time()
            if sleep_for > 0:
                await asyncio.sleep(min(sleep_for, 60.0))
            now = time.time()
            window_start = now - 60.0


def get_rate_limiter(rpm: int | None = None) -> HostRateLimiter | RedisHostRateLimiter | None:
    """Get rate limiter. Uses Redis when redis_url is set, else in-memory."""
    global _limiter
    if rpm is None:
        from traceapi.config import settings
        rpm = settings.per_host_rpm
    if rpm <= 0:
        return None
    if _limiter is None:
        from traceapi.config import settings
        redis_url = settings.redis_url or ""
        if redis_url:
            try:
                _limiter = RedisHostRateLimiter(rpm, redis_url)
            except ImportError:
                _limiter = HostRateLimiter(rpm)
        else:
            _limiter = HostRateLimiter(rpm)
    return _limiter
