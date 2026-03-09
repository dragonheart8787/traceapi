"""Playwright browser pool — fixed N instances, warm contexts, circuit breaker."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from traceapi.config import settings

logger = logging.getLogger(__name__)

_pool: BrowserPool | None = None
_failure_counts: dict[str, int] = defaultdict(int)
_circuit_open_until: dict[str, float] = {}


@dataclass
class PoolConfig:
    pool_size: int = 2
    context_timeout_ms: int = 30_000
    circuit_failure_threshold: int = 5
    circuit_cooldown_s: float = 300.0


def _source_key(url: str) -> str:
    from urllib.parse import urlparse
    try:
        return urlparse(url).netloc or "unknown"
    except Exception:
        return "unknown"


def _is_circuit_open(source_key: str) -> bool:
    until = _circuit_open_until.get(source_key, 0)
    return time.monotonic() < until


def _record_failure(source_key: str, config: PoolConfig) -> None:
    _failure_counts[source_key] += 1
    if _failure_counts[source_key] >= config.circuit_failure_threshold:
        _circuit_open_until[source_key] = time.monotonic() + config.circuit_cooldown_s
        logger.warning("Playwright circuit open for %s (failures=%d)", source_key, _failure_counts[source_key])


def _record_success(source_key: str) -> None:
    _failure_counts[source_key] = 0


class BrowserPool:
    """Pool of N Playwright browser instances. Reuses contexts, new page per request."""

    def __init__(self, size: int = 2) -> None:
        self._size = size
        self._browsers: list[Any] = []
        self._lock = asyncio.Lock()
        self._available: asyncio.Queue[Any] = asyncio.Queue()
        self._playwright: Any = None

    async def _ensure_started(self) -> None:
        if self._playwright is not None:
            return
        from playwright.async_api import async_playwright
        self._playwright = await async_playwright().start()
        for _ in range(self._size):
            browser = await self._playwright.chromium.launch(headless=True)
            self._browsers.append(browser)
            self._available.put_nowait(browser)

    async def acquire(self, timeout_ms: int = 30_000) -> Any:
        """Get a browser from the pool. Caller must call release(browser) when done."""
        await self._ensure_started()
        try:
            return await asyncio.wait_for(self._available.get(), timeout=timeout_ms / 1000.0)
        except asyncio.TimeoutError:
            raise RuntimeError("Playwright pool exhausted (timeout)")

    def release(self, browser: Any) -> None:
        self._available.put_nowait(browser)

    async def close(self) -> None:
        for b in self._browsers:
            try:
                await b.close()
            except Exception:
                pass
        self._browsers.clear()
        if self._playwright:
            await self._playwright.stop()
            self._playwright = None


def get_pool(size: int | None = None) -> BrowserPool | None:
    global _pool
    if _pool is None:
        sz = size or getattr(settings, "playwright_pool_size", 2)
        _pool = BrowserPool(size=sz)
    return _pool


async def fetch_with_pool(url: str, step: Any, cas: Any) -> Any:
    """Fetch using pooled browser. Circuit breaker: after N failures for same host, skip/downgrade."""
    from traceapi.engine.steps.fetch_playwright import FetchResult
    from traceapi.core.hashing import sha256_bytes
    from traceapi.core.ssrf import validate_url

    validated_url = validate_url(url)
    source_key = _source_key(url)
    config = PoolConfig(
        pool_size=getattr(settings, "playwright_pool_size", 2),
        circuit_failure_threshold=getattr(settings, "playwright_circuit_failures", 5),
        circuit_cooldown_s=getattr(settings, "playwright_circuit_cooldown_s", 300.0),
    )

    if _is_circuit_open(source_key):
        raise RuntimeError(
            f"Playwright circuit open for {source_key} (too many failures). "
            "Try HTTP fetch or wait for cooldown."
        )

    pool = get_pool(config.pool_size)
    browser = None
    t0 = time.time()
    try:
        browser = await pool.acquire(config.context_timeout_ms)
        context = await browser.new_context(java_script_enabled=True, bypass_csp=True)
        try:
            page = await context.new_page()
            response = await page.goto(
                validated_url,
                wait_until="networkidle",
                timeout=step.timeout_ms,
            )
            raw_bytes = (await page.content()).encode("utf-8")
        finally:
            await context.close()

        _record_success(source_key)
        elapsed_ms = int((time.time() - t0) * 1000)
        digest = sha256_bytes(raw_bytes)
        cas.put(raw_bytes)

        url_final = page.url if page else url
        fetch_meta = {
            "engine": "playwright",
            "url": url,
            "url_final": url_final,
            "status_code": response.status if response else 0,
            "elapsed_ms": elapsed_ms,
            "content_length": len(raw_bytes),
            "content_type": "text/html",
        }

        return FetchResult(
            raw_bytes=raw_bytes,
            raw_sha256=digest,
            raw_ref=digest,
            headers={},
            fetch_meta=fetch_meta,
        )
    except Exception as e:
        _record_failure(source_key, config)
        raise
    finally:
        if browser:
            pool.release(browser)
