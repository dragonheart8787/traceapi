"""Playwright-based fetch step for dynamic/JS-rendered pages. Uses pool when enabled."""

from __future__ import annotations

from traceapi.config import settings
from traceapi.core.cas import CAS
from traceapi.engine.pipeline_spec import FetchStep
from traceapi.engine.steps.fetch_http import FetchResult


async def execute_fetch_playwright(
    url: str,
    step: FetchStep,
    cas: CAS,
) -> FetchResult:
    """Fetch a URL using Playwright. Uses browser pool when playwright_pool_size > 0."""
    use_pool = getattr(settings, "playwright_pool_size", 0) > 0

    if use_pool:
        try:
            from traceapi.engine.playwright_pool import fetch_with_pool
            return await fetch_with_pool(url, step, cas)
        except ImportError:
            pass

    return await _fetch_standalone(url, step, cas)


async def _fetch_standalone(url: str, step: FetchStep, cas: CAS) -> FetchResult:
    """Original per-request browser launch (no pool)."""
    import time
    from typing import Any

    from traceapi.core.hashing import sha256_bytes
    from traceapi.core.ssrf import validate_url

    validated_url = validate_url(url)
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        raise RuntimeError(
            "Playwright is not installed. Install with: pip install 'traceapi[playwright]'"
        )

    t0 = time.time()
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            context = await browser.new_context(
                java_script_enabled=True,
                bypass_csp=True,
            )
            page = await context.new_page()
            response = await page.goto(
                validated_url,
                wait_until="networkidle",
                timeout=step.timeout_ms,
            )
            raw_bytes = (await page.content()).encode("utf-8")
        finally:
            await browser.close()

    elapsed_ms = int((time.time() - t0) * 1000)
    digest = sha256_bytes(raw_bytes)
    cas.put(raw_bytes)

    fetch_meta: dict[str, Any] = {
        "engine": "playwright",
        "url": url,
        "url_final": page.url if page else url,
        "status_code": response.status if response else 0,
        "elapsed_ms": elapsed_ms,
        "content_length": len(raw_bytes),
        "content_type": "text/html",
    }

    from traceapi.engine.steps.fetch_http import FetchResult
    return FetchResult(
        raw_bytes=raw_bytes,
        raw_sha256=digest,
        raw_ref=digest,
        headers={},
        fetch_meta=fetch_meta,
    )
