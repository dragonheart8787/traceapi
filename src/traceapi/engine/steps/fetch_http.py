"""HTTP fetch step — retrieve content from a URL with SSRF protection.

Supports streaming to avoid loading large responses entirely in memory.
"""

from __future__ import annotations

import tempfile
import time
from pathlib import Path

import httpx

from traceapi.config import settings
from traceapi.core.cas import CAS
from traceapi.core.hashing import sha256_bytes
from traceapi.core.sanitizer import sanitize_headers
from traceapi.core.ssrf import validate_url
from traceapi.engine.pipeline_spec import FetchStep


async def _fetch_streaming(
    client: httpx.AsyncClient,
    url: str,
    headers: dict,
    max_bytes: int,
    timeout: httpx.Timeout | None = None,
    follow_redirects: bool = True,
) -> tuple[bytes, str, int, dict]:
    """Stream response in chunks to limit memory. Returns (body, url_final, status, headers)."""
    chunk_size = settings.fetch_stream_chunk_size
    chunks: list[bytes] = []
    total = 0
    url_final = url
    status_code = 0
    resp_headers: dict[str, str] = {}
    kw: dict = {"headers": headers}
    if timeout is not None:
        kw["timeout"] = timeout
    kw["follow_redirects"] = follow_redirects
    async with client.stream("GET", url, **kw) as resp:
        url_final = str(resp.url)
        status_code = resp.status_code
        resp_headers = dict(resp.headers)
        if status_code == 304:
            return b"", url_final, 304, resp_headers
        async for chunk in resp.aiter_bytes(chunk_size):
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"Response exceeds {max_bytes} bytes (streaming)")
            chunks.append(chunk)
    return b"".join(chunks), url_final, status_code, resp_headers


class FetchResult:
    def __init__(
        self,
        raw_bytes: bytes,
        raw_sha256: str,
        raw_ref: str,
        headers: dict[str, str],
        fetch_meta: dict,
        *,
        cached: bool = False,
    ):
        self.raw_bytes = raw_bytes
        self.raw_sha256 = raw_sha256
        self.raw_ref = raw_ref
        self.headers = headers
        self.fetch_meta = fetch_meta
        self.cached = cached


async def execute_fetch_http(
    url: str,
    step: FetchStep,
    cas: CAS,
    *,
    source_id: str | None = None,
    last_etag: str | None = None,
    last_modified: str | None = None,
) -> FetchResult:
    """Fetch a URL via HTTP(S), store raw bytes in CAS."""
    from traceapi.core.rate_limit import get_rate_limiter
    limiter = get_rate_limiter()
    if limiter:
        await limiter.acquire(url)
    validated_url = validate_url(url)
    t0 = time.time()
    try:
        return await _do_fetch(
            url, validated_url, step, cas, t0,
            source_id=source_id,
            last_etag=last_etag,
            last_modified=last_modified,
        )
    except Exception:
        try:
            from traceapi.core.metrics import record_fetch
            record_fetch("error", (time.time() - t0))
        except Exception:
            pass
        raise


async def _do_fetch(
    url: str,
    validated_url: str,
    step: FetchStep,
    cas: CAS,
    t0: float,
    *,
    source_id: str | None = None,
    last_etag: str | None = None,
    last_modified: str | None = None,
) -> FetchResult:
    from traceapi.core.http_client import get_httpx_client

    max_bytes = settings.fetch_max_bytes
    use_stream = max_bytes > 0

    client = get_httpx_client()
    timeout = httpx.Timeout(step.timeout_ms / 1000)
    max_redirects = min(5, settings.fetch_max_redirects)

    headers = dict(step.headers) if step.headers else {}
    if last_etag:
        headers["If-None-Match"] = last_etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified

    if use_stream:
        raw_bytes, url_final, status_code, resp_headers = await _fetch_streaming(
            client, validated_url, headers, max_bytes,
            timeout=timeout, follow_redirects=step.follow_redirects,
        )
        if status_code == 304:
            return FetchResult(
                raw_bytes=b"",
                raw_sha256="",
                raw_ref="",
                headers={},
                fetch_meta={"engine": "http", "url": url, "status_code": 304, "cached": True},
                cached=True,
            )
    else:
        resp = await client.get(
            validated_url,
            headers=headers,
            timeout=timeout,
            follow_redirects=step.follow_redirects,
        )
        if resp.status_code == 304:
            return FetchResult(
                raw_bytes=b"",
                raw_sha256="",
                raw_ref="",
                headers={},
                fetch_meta={"engine": "http", "url": url, "status_code": 304, "cached": True},
                cached=True,
            )
        raw_bytes = resp.content
        if max_bytes > 0 and len(raw_bytes) > max_bytes:
            raise ValueError(f"Response exceeds {max_bytes} bytes")
        url_final = str(resp.url)
        status_code = resp.status_code
        resp_headers = dict(resp.headers)

    elapsed_ms = int((time.time() - t0) * 1000)
    digest = sha256_bytes(raw_bytes)
    cas.put(raw_bytes)

    try:
        from traceapi.core.metrics import record_fetch
        record_fetch("ok", elapsed_ms / 1000.0)
    except Exception:
        pass

    sanitized_headers = sanitize_headers(resp_headers)

    etag = resp_headers.get("etag") or resp_headers.get("ETag")
    last_modified = resp_headers.get("last-modified") or resp_headers.get("Last-Modified")

    fetch_meta = {
        "engine": "http",
        "url": url,
        "url_final": url_final,
        "status_code": status_code,
        "elapsed_ms": elapsed_ms,
        "content_length": len(raw_bytes),
        "content_type": resp_headers.get("content-type", ""),
        "etag": etag,
        "last_modified": last_modified,
    }

    return FetchResult(
        raw_bytes=raw_bytes,
        raw_sha256=digest,
        raw_ref=digest,
        headers=sanitized_headers,
        fetch_meta=fetch_meta,
    )
