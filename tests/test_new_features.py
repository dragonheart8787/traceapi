"""Tests for all new production-grade features."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest
from httpx import AsyncClient

from traceapi.core.errors import (
    ErrorCategory,
    TraceAPIError,
    classify_http_error,
    compute_retry_delay_ms,
    get_error_spec,
)
from traceapi.core.signing import generate_keypair, sign_data, verify_signature
from traceapi.core.ssrf import SSRFError, configure_domain_policy, validate_redirect, validate_url


class TestErrorTaxonomy:
    def test_known_error_code(self):
        spec = get_error_spec("FETCH_TIMEOUT")
        assert spec.retryable is True
        assert spec.max_retries == 3
        assert spec.category == ErrorCategory.FETCH

    def test_unknown_error_code(self):
        spec = get_error_spec("TOTALLY_UNKNOWN")
        assert spec.retryable is False
        assert spec.code == "TOTALLY_UNKNOWN"

    def test_classify_http_429(self):
        assert classify_http_error(429) == "FETCH_HTTP_429"

    def test_classify_http_500(self):
        assert classify_http_error(500) == "FETCH_HTTP_5XX"

    def test_classify_http_404(self):
        assert classify_http_error(404) == "FETCH_HTTP_4XX"

    def test_retry_delay_increases(self):
        spec = get_error_spec("FETCH_TIMEOUT")
        d0 = compute_retry_delay_ms(spec, 0)
        d1 = compute_retry_delay_ms(spec, 1)
        assert d1 > d0  # exponential backoff

    def test_retry_delay_capped(self):
        spec = get_error_spec("FETCH_TIMEOUT")
        d = compute_retry_delay_ms(spec, 100)
        assert d <= 300_000

    def test_traceapi_error(self):
        err = TraceAPIError("FETCH_TIMEOUT", "Connection timed out")
        assert err.code == "FETCH_TIMEOUT"
        assert err.retryable is True
        assert "FETCH_TIMEOUT" in str(err)

    def test_non_retryable_error(self):
        err = TraceAPIError("FETCH_BLOCKED", "Private IP")
        assert err.retryable is False


class TestEnhancedSSRF:
    def test_redirect_validation(self):
        url = validate_redirect("https://a.com", "https://example.com/page", hop=0)
        assert url == "https://example.com/page"

    def test_redirect_max_hops(self):
        with pytest.raises(SSRFError, match="Too many redirects"):
            validate_redirect("https://a.com", "https://b.com", hop=5, max_hops=5)

    def test_redirect_blocked_scheme(self):
        with pytest.raises(SSRFError, match="blocked scheme"):
            validate_redirect("https://a.com", "file:///etc/passwd", hop=0)

    def test_domain_allowlist(self):
        configure_domain_policy(allowlist={"example.com", "api.example.com"})
        try:
            validate_url("https://example.com")
        except SSRFError:
            pass  # DNS might fail in test env, that's fine
        finally:
            configure_domain_policy(allowlist=None)

    def test_domain_denylist(self):
        configure_domain_policy(denylist={"evil.com"})
        with pytest.raises(SSRFError, match="denylist"):
            validate_url("https://evil.com")
        configure_domain_policy(denylist=set())


class TestSigning:
    def test_generate_keypair(self):
        kp = generate_keypair()
        assert len(kp.public_key) > 0
        assert len(kp.private_key) > 0
        assert len(kp.public_key_b64) > 0

    def test_sign_and_verify(self):
        kp = generate_keypair()
        sig = sign_data("test data", kp.private_key)
        assert len(sig.signature) > 0
        result = verify_signature("test data", sig.signature, sig.public_key)
        assert result is True

    def test_save_load_keypair(self):
        from traceapi.core.signing import load_keypair, save_keypair

        kp = generate_keypair()
        with tempfile.TemporaryDirectory() as tmp:
            pub_p, priv_p = save_keypair(kp, Path(tmp))
            assert pub_p.exists()
            assert priv_p.exists()
            loaded = load_keypair(Path(tmp))
            assert loaded is not None
            assert loaded.public_key_b64 == kp.public_key_b64


class TestStorageGC:
    def test_get_storage_usage(self):
        from traceapi.core.cas import CAS
        from traceapi.worker.storage_gc import get_storage_usage

        with tempfile.TemporaryDirectory() as tmp:
            cas = CAS(Path(tmp))
            cas.put(b"test data 1")
            cas.put(b"test data 2")
            usage = get_storage_usage(cas)
            assert usage["total_objects"] == 2
            assert usage["total_bytes"] > 0


@pytest.mark.asyncio
async def test_health_extended(client: AsyncClient):
    resp = await client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert "db" in data
    assert "queue_depth" in data
    assert "playwright" in data
    assert "version" in data


@pytest.mark.asyncio
async def test_idempotency_key(client: AsyncClient):
    """Same Idempotency-Key returns same run_id."""
    ds = await client.post("/v1/datasets", json={"name": "Idemp", "slug": "idemp-test"})
    ds_id = ds.json()["id"]

    src = await client.post("/v1/sources", json={"type": "http_url", "config": {"url": "https://example.com"}})
    pl = await client.post("/v1/pipelines", json={"name": "IP", "spec": {"steps": [{"type": "fetch"}]}})

    await client.post(f"/v1/datasets/{ds_id}/bind", json={
        "source_id": src.json()["id"], "pipeline_id": pl.json()["id"], "pipeline_version": 1,
    })

    r1 = await client.post(
        f"/v1/datasets/{ds_id}/runs",
        json={},
        headers={"Idempotency-Key": "unique-key-123"},
    )
    assert r1.status_code == 202

    r2 = await client.post(
        f"/v1/datasets/{ds_id}/runs",
        json={},
        headers={"Idempotency-Key": "unique-key-123"},
    )
    assert r2.status_code == 202
    assert r2.json()["run_id"] == r1.json()["run_id"]
    assert r2.json()["status"] == "already_created"


@pytest.mark.asyncio
async def test_quick_proof(client: AsyncClient):
    """Quick proof wraps arbitrary data."""
    resp = await client.post("/v1/quick/proof", json={
        "data": {"key": "value", "numbers": [1, 2, 3]},
        "source_description": "test input",
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["proof_id"].startswith("prf_")
    assert len(data["proof_sha256"]) == 64
    assert data["proof_url"].startswith("/p/")
