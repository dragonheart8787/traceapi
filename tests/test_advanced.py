"""Tests for advanced features: noise filter, change summary, reliability, redaction, templates, lineage."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


# =============== Noise Filter (unit) ===============

class TestNoiseFilter:
    def test_ignore_fields(self):
        from traceapi.core.noise_filter import IgnoreRules, filter_rows_for_diff
        rules = IgnoreRules(ignore_fields=["timestamp", "last_updated"])
        rows = [{"id": 1, "price": 100, "timestamp": "2026-01-01", "last_updated": "now"}]
        filtered = filter_rows_for_diff(rows, rules)
        assert filtered == [{"id": 1, "price": 100}]

    def test_ignore_regex(self):
        from traceapi.core.noise_filter import IgnoreRules, filter_rows_for_diff
        rules = IgnoreRules(ignore_regex=[r"^session_", r"^csrf"])
        rows = [{"id": 1, "session_id": "abc", "csrf_token": "xyz", "name": "test"}]
        filtered = filter_rows_for_diff(rows, rules)
        assert filtered == [{"id": 1, "name": "test"}]

    def test_significance_threshold(self):
        from traceapi.core.noise_filter import IgnoreRules, is_significant
        rules = IgnoreRules(significance_threshold=0.5)
        diff_low = {"summary": {"added": 0, "removed": 0, "modified": 1}}
        assert not is_significant(diff_low, rules, total_rows=10)
        diff_high = {"summary": {"added": 3, "removed": 2, "modified": 1}}
        assert is_significant(diff_high, rules, total_rows=10)

    def test_filter_json_diff_changes(self):
        from traceapi.core.noise_filter import IgnoreRules, filter_json_diff_changes
        rules = IgnoreRules(ignore_fields=["timestamp"])
        changes = [
            {"op": "replace", "path": "/0/timestamp", "old": "a", "new": "b"},
            {"op": "replace", "path": "/0/price", "old": 10, "new": 20},
        ]
        filtered = filter_json_diff_changes(changes, rules)
        assert len(filtered) == 1
        assert filtered[0]["path"] == "/0/price"

    def test_from_dict(self):
        from traceapi.core.noise_filter import IgnoreRules
        rules = IgnoreRules.from_dict({
            "ignore_fields": ["ts"],
            "ignore_regex": [r"^tmp_"],
            "significance_threshold": 0.1,
        })
        assert rules.should_ignore_field("ts")
        assert rules.should_ignore_field("tmp_abc")
        assert not rules.should_ignore_field("price")
        assert rules.significance_threshold == 0.1


# =============== Change Summary (unit) ===============

class TestChangeSummary:
    def test_table_diff_summary(self):
        from traceapi.core.change_summary import build_change_summary
        diff = {
            "type": "table",
            "summary": {"added": 1, "removed": 0, "modified": 1},
            "added": [{"key": "SKU-8821", "row": {"name": "Widget"}}],
            "removed": [],
            "modified": [{"key": "SKU-100", "changes": {"price": {"old": 199, "new": 249}}}],
        }
        result = build_change_summary(diff)
        assert result["total_changes"] == 2
        assert "added" in result["headline"].lower() or "1 added" in result["headline"]
        assert any("price" in e.get("message", "").lower() for e in result["entries"])

    def test_json_diff_summary(self):
        from traceapi.core.change_summary import build_change_summary
        diff = {
            "type": "json",
            "summary": {"added": 0, "removed": 0, "modified": 1},
            "changes": [{"op": "replace", "path": "/status", "old": "active", "new": "inactive"}],
        }
        result = build_change_summary(diff)
        assert result["total_changes"] == 1
        assert any("status" in e.get("message", "").lower() for e in result["entries"])

    def test_price_change_severity(self):
        from traceapi.core.change_summary import _infer_severity
        assert _infer_severity("price", 100, 200) == "critical"
        assert _infer_severity("name", "a", "b") == "info"
        assert _infer_severity("policy_text", "old", "new") == "warning"


# =============== Redaction (unit) ===============

class TestRedaction:
    def test_redact_email(self):
        from traceapi.core.redaction import redact_string
        text = "Contact alice@example.com for details"
        redacted, count = redact_string(text)
        assert "[REDACTED_EMAIL]" in redacted
        assert count == 1

    def test_redact_rows(self):
        from traceapi.core.redaction import redact_rows
        rows = [{"name": "Alice", "email": "alice@test.com", "score": 95}]
        redacted, stats = redact_rows(rows)
        assert "[REDACTED_EMAIL]" in redacted[0]["email"]
        assert stats["total_redactions"] >= 1
        assert "email" in stats["fields_affected"]

    def test_no_redaction_needed(self):
        from traceapi.core.redaction import redact_rows
        rows = [{"id": 1, "value": "hello"}]
        redacted, stats = redact_rows(rows)
        assert redacted == rows
        assert stats["total_redactions"] == 0


# =============== API Integration Tests ===============

@pytest.mark.asyncio
async def test_ignore_rules_crud(client: AsyncClient):
    ds = await client.post("/v1/datasets", json={"name": "IR Test", "slug": "ir-test"})
    ds_id = ds.json()["id"]

    r = await client.get(f"/v1/datasets/{ds_id}/ignore-rules")
    assert r.status_code == 200

    r2 = await client.put(f"/v1/datasets/{ds_id}/ignore-rules", json={
        "ignore_fields": ["timestamp", "last_updated"],
        "ignore_regex": [r"^session_"],
        "significance_threshold": 0.05,
    })
    assert r2.status_code == 200
    assert r2.json()["ignore_fields"] == ["timestamp", "last_updated"]

    r3 = await client.get(f"/v1/datasets/{ds_id}/ignore-rules")
    assert "timestamp" in r3.json().get("ignore_fields", [])


@pytest.mark.asyncio
async def test_source_reliability(client: AsyncClient):
    ds = await client.post("/v1/datasets", json={"name": "Rel Test", "slug": "rel-test"})
    ds_id = ds.json()["id"]
    r = await client.get(f"/v1/datasets/{ds_id}/reliability")
    assert r.status_code == 200
    d = r.json()
    assert "overall_score" in d
    assert "rating" in d


@pytest.mark.asyncio
async def test_incident_mode(client: AsyncClient):
    ds = await client.post("/v1/datasets", json={"name": "Inc Test", "slug": "inc-test"})
    ds_id = ds.json()["id"]
    r = await client.get(f"/v1/datasets/{ds_id}/incident")
    assert r.status_code == 200
    assert r.json()["incident_mode"] is False


@pytest.mark.asyncio
async def test_templates_list(client: AsyncClient):
    r = await client.get("/v1/templates")
    assert r.status_code == 200
    assert "github-releases" in r.json()["templates"]
    assert "json-api" in r.json()["templates"]


@pytest.mark.asyncio
async def test_redact_preview(client: AsyncClient):
    r = await client.post("/v1/redact/preview", json={
        "data": [{"email": "test@example.com", "name": "Alice"}],
    })
    assert r.status_code == 200
    assert "[REDACTED_EMAIL]" in r.json()["redacted"][0]["email"]


@pytest.mark.asyncio
async def test_policy_suggestions(client: AsyncClient):
    ds = await client.post("/v1/datasets", json={"name": "Policy", "slug": "policy-test"})
    ds_id = ds.json()["id"]
    r = await client.get(f"/v1/datasets/{ds_id}/policy-suggestions")
    assert r.status_code == 200
    d = r.json()
    assert "dataset_id" in d
    assert "suggestions" in d
    assert "reliability" in d


@pytest.mark.asyncio
async def test_dataset_trends(client: AsyncClient):
    ds = await client.post("/v1/datasets", json={"name": "Trends", "slug": "trends-test"})
    ds_id = ds.json()["id"]
    r = await client.get(f"/v1/datasets/{ds_id}/trends", params={"days": 30})
    assert r.status_code == 200
    d = r.json()
    assert "change_frequency_curve" in d
    assert "stability_curve" in d
    assert "anomaly_spikes" in d


@pytest.mark.asyncio
async def test_predict_changes(client: AsyncClient):
    ds = await client.post("/v1/datasets", json={"name": "Pred", "slug": "pred-test"})
    ds_id = ds.json()["id"]
    r = await client.get(f"/v1/datasets/{ds_id}/predict-changes")
    assert r.status_code == 200
    d = r.json()
    assert "dataset_id" in d
    assert "fields_most_likely_to_change" in d


@pytest.mark.asyncio
async def test_failure_risk(client: AsyncClient):
    ds = await client.post("/v1/datasets", json={"name": "Fail", "slug": "fail-test"})
    ds_id = ds.json()["id"]
    r = await client.get(f"/v1/datasets/{ds_id}/failure-risk")
    assert r.status_code == 200
    d = r.json()
    assert "risk_score" in d
    assert "recommendations" in d


@pytest.mark.asyncio
async def test_resource_hints(client: AsyncClient):
    ds = await client.post("/v1/datasets", json={"name": "Res", "slug": "res-test"})
    ds_id = ds.json()["id"]
    r = await client.get(f"/v1/datasets/{ds_id}/resource-hints")
    assert r.status_code == 200
    d = r.json()
    assert "timeout_ms" in d
    assert "concurrency" in d


@pytest.mark.asyncio
async def test_cross_dataset_correlation(client: AsyncClient):
    r = await client.get("/v1/analytics/cross-dataset")
    assert r.status_code == 200
    d = r.json()
    assert "correlated_groups" in d


@pytest.mark.asyncio
async def test_reputation_rankings(client: AsyncClient):
    r = await client.get("/v1/reputation/rankings")
    assert r.status_code == 200
    d = r.json()
    assert "rankings" in d


@pytest.mark.asyncio
async def test_semantic_impact(client: AsyncClient):
    r = await client.post("/v1/analytics/semantic-impact", json={"changes": []})
    assert r.status_code == 200
    d = r.json()
    assert "has_text_changes" in d
