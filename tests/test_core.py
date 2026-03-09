"""Tests for core modules: hashing, CAS, SSRF, sanitizer, ids."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from traceapi.core.cas import CAS
from traceapi.core.hashing import (
    canonical_json,
    canonical_json_hash,
    compute_proof_sha256,
    compute_run_sha256,
    sha256_bytes,
    sha256_str,
)
from traceapi.core.ids import dataset_id, pipeline_id, proof_id, run_id, source_id, schema_id
from traceapi.core.sanitizer import sanitize_headers, sanitize_url
from traceapi.core.ssrf import SSRFError, validate_url


class TestHashing:
    def test_sha256_bytes(self):
        h = sha256_bytes(b"hello")
        assert len(h) == 64
        assert h == "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"

    def test_sha256_str(self):
        h = sha256_str("hello")
        assert h == sha256_bytes(b"hello")

    def test_canonical_json_deterministic(self):
        a = {"b": 2, "a": 1}
        b = {"a": 1, "b": 2}
        assert canonical_json(a) == canonical_json(b)

    def test_canonical_json_hash(self):
        obj = {"key": "value"}
        h = canonical_json_hash(obj)
        assert len(h) == 64

    def test_compute_run_sha256(self):
        h = compute_run_sha256("snap", "spec", ["s1", "s2"], "final", ["a1"])
        assert len(h) == 64

    def test_compute_proof_sha256(self):
        h = compute_proof_sha256("run", "snap", "spec", ["a1"])
        assert len(h) == 64


class TestCAS:
    def test_put_and_get(self):
        with tempfile.TemporaryDirectory() as tmp:
            cas = CAS(Path(tmp))
            data = b"test data"
            digest = cas.put(data)
            assert len(digest) == 64
            assert cas.get(digest) == data

    def test_dedup(self):
        with tempfile.TemporaryDirectory() as tmp:
            cas = CAS(Path(tmp))
            d1 = cas.put(b"same")
            d2 = cas.put(b"same")
            assert d1 == d2

    def test_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            cas = CAS(Path(tmp))
            d = cas.put(b"x")
            assert cas.exists(d)
            assert not cas.exists("0" * 64)

    def test_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            cas = CAS(Path(tmp))
            d = cas.put(b"12345")
            assert cas.size(d) == 5


class TestSSRF:
    def test_valid_url(self):
        url = validate_url("https://example.com")
        assert url == "https://example.com"

    def test_block_localhost(self):
        with pytest.raises(SSRFError):
            validate_url("http://localhost/test")

    def test_block_private_ip(self):
        with pytest.raises(SSRFError):
            validate_url("http://192.168.1.1/data")

    def test_block_file_scheme(self):
        with pytest.raises(SSRFError):
            validate_url("file:///etc/passwd")

    def test_block_metadata(self):
        with pytest.raises(SSRFError):
            validate_url("http://169.254.169.254/latest/meta-data")


class TestSanitizer:
    def test_sanitize_headers(self):
        headers = {"Authorization": "Bearer secret", "Content-Type": "text/html"}
        result = sanitize_headers(headers)
        assert result["Authorization"] == "[REDACTED]"
        assert result["Content-Type"] == "text/html"

    def test_sanitize_url(self):
        url = "https://api.example.com/data?api_key=secret&format=json"
        result = sanitize_url(url)
        assert "secret" not in result
        assert "format=json" in result


class TestIds:
    def test_unique_ids(self):
        ids = {dataset_id() for _ in range(100)}
        assert len(ids) == 100

    def test_prefixes(self):
        assert dataset_id().startswith("ds_")
        assert source_id().startswith("src_")
        assert pipeline_id().startswith("pl_")
        assert run_id().startswith("run_")
        assert proof_id().startswith("prf_")
        assert schema_id().startswith("sch_")