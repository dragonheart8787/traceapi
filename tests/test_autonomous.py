"""Tests for autonomous system features: adaptive scheduling, ignore suggest, self-heal, compliance, RBAC."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


# =============== Adaptive Schedule (unit) ===============

class TestAdaptiveSchedule:
    @pytest.mark.asyncio
    async def test_recommend_insufficient_data(self):
        from unittest.mock import AsyncMock, MagicMock, patch
        from traceapi.core.adaptive_schedule import recommend_interval

        mock_db = AsyncMock()
        mock_db.get = AsyncMock(return_value=None)
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = []
        mock_db.execute = AsyncMock(return_value=mock_result)

        result = await recommend_interval(mock_db, "ds_test", 60, lookback_runs=20)
        assert result["reason"] == "insufficient_data"
        assert result["recommended_minutes"] == 60


# =============== Self-Heal (unit) ===============

class TestSelfHeal:
    def test_json_recovery_from_nested(self):
        import json
        from traceapi.core.self_heal import attempt_parse_recovery
        data = json.dumps({"data": [{"id": 1}, {"id": 2}]}).encode()
        result = attempt_parse_recovery(data, "json", None, "$.nonexistent")
        assert result is not None
        assert len(result["rows"]) == 2
        assert "recovery_method" in result

    def test_html_recovery(self):
        from traceapi.core.self_heal import attempt_parse_recovery
        html = b"<html><body><table><tr><th>A</th></tr><tr><td>1</td></tr></table></body></html>"
        result = attempt_parse_recovery(html, "html_table", ".nonexistent-class", None)
        assert result is not None
        assert result["format"] == "html_table"
        assert len(result["rows"]) > 0

    def test_build_heal_report(self):
        from traceapi.core.self_heal import build_heal_report
        recovery = {"format": "json", "selector": None, "jsonpath": "$.data", "rows": [{"id": 1}], "recovery_method": "jsonpath_fallback:$.data"}
        report = build_heal_report("json", None, "$.nonexistent", recovery)
        assert report["healed"] is True
        assert report["rows_recovered"] == 1


# =============== Compliance (unit) ===============

class TestCompliance:
    @pytest.mark.asyncio
    async def test_check_compliance_not_found(self):
        from unittest.mock import AsyncMock
        from traceapi.core.compliance import check_compliance
        mock_db = AsyncMock()
        mock_db.get = AsyncMock(return_value=None)
        result = await check_compliance(mock_db, "ds_nonexistent")
        assert result["enabled"] is False


# =============== Access Control (unit) ===============

class TestAccessControl:
    def test_admin_scopes(self):
        from traceapi.core.access_control import get_scopes, get_role
        scopes = get_scopes(None)
        assert "admin:keys" in scopes
        assert get_role(None) == "admin"

    def test_viewer_role(self):
        from unittest.mock import MagicMock
        from traceapi.core.access_control import get_role, has_scope
        key = MagicMock()
        key.scopes = '["datasets:read", "runs:read", "proofs:read"]'
        assert get_role(key) == "viewer"
        assert has_scope(key, "datasets:read")
        assert not has_scope(key, "datasets:write")

    def test_require_scope_raises(self):
        from unittest.mock import MagicMock
        from fastapi import HTTPException
        from traceapi.core.access_control import require_scope
        key = MagicMock()
        key.scopes = '["datasets:read"]'
        with pytest.raises(HTTPException) as exc_info:
            require_scope(key, "admin:keys")
        assert exc_info.value.status_code == 403

    def test_scopes_for_role(self):
        from traceapi.core.access_control import scopes_for_role
        admin_scopes = scopes_for_role("admin")
        assert "admin:keys" in admin_scopes
        editor_scopes = scopes_for_role("editor")
        assert "datasets:write" in editor_scopes
        assert "admin:keys" not in editor_scopes


# =============== Ignore Suggestion (unit) ===============

class TestIgnoreSuggest:
    def test_classify_noise_field(self):
        from traceapi.core.ignore_suggest import _classify_noise_field
        assert "timestamp" in _classify_noise_field("timestamp", 0.95).lower()
        assert "session" in _classify_noise_field("session_id", 0.9).lower()
        assert "ephemeral" in _classify_noise_field("random_field", 0.85).lower()
        assert "%" in _classify_noise_field("unknown_xyz", 0.85)


# =============== API Integration Tests ===============

@pytest.mark.asyncio
async def test_whoami(client: AsyncClient):
    r = await client.get("/v1/auth/whoami")
    assert r.status_code == 200
    assert r.json()["role"] == "admin"


@pytest.mark.asyncio
async def test_list_roles(client: AsyncClient):
    r = await client.get("/v1/auth/roles")
    assert r.status_code == 200
    assert "admin" in r.json()["roles"]
    assert "viewer" in r.json()["roles"]


@pytest.mark.asyncio
async def test_schedule_recommend(client: AsyncClient):
    ds = await client.post("/v1/datasets", json={"name": "Sched Test", "slug": "sched-test"})
    ds_id = ds.json()["id"]
    r = await client.get(f"/v1/datasets/{ds_id}/schedule/recommend")
    assert r.status_code == 200
    assert "recommended_minutes" in r.json()


@pytest.mark.asyncio
async def test_suggest_ignores(client: AsyncClient):
    ds = await client.post("/v1/datasets", json={"name": "Suggest Test", "slug": "suggest-test"})
    ds_id = ds.json()["id"]
    r = await client.get(f"/v1/datasets/{ds_id}/suggest-ignores")
    assert r.status_code == 200
    assert "suggestions" in r.json()


@pytest.mark.asyncio
async def test_compliance_status(client: AsyncClient):
    ds = await client.post("/v1/datasets", json={"name": "Comp Test", "slug": "comp-test"})
    ds_id = ds.json()["id"]
    r = await client.get(f"/v1/datasets/{ds_id}/compliance")
    assert r.status_code == 200
    assert r.json()["enabled"] is False


@pytest.mark.asyncio
async def test_enable_compliance(client: AsyncClient):
    ds = await client.post("/v1/datasets", json={"name": "Comp2", "slug": "comp-enable"})
    ds_id = ds.json()["id"]
    r = await client.post(f"/v1/datasets/{ds_id}/compliance/enable", json={"require_signature": False})
    assert r.status_code == 200
    assert r.json()["status"] == "enabled"

    r2 = await client.get(f"/v1/datasets/{ds_id}/compliance")
    assert r2.json()["enabled"] is True


@pytest.mark.asyncio
async def test_audit_trail(client: AsyncClient):
    ds = await client.post("/v1/datasets", json={"name": "Audit", "slug": "audit-test"})
    ds_id = ds.json()["id"]
    r = await client.get(f"/v1/datasets/{ds_id}/audit-trail")
    assert r.status_code == 200
    assert isinstance(r.json()["trail"], list)


@pytest.mark.asyncio
async def test_feedback_summary(client: AsyncClient):
    ds = await client.post("/v1/datasets", json={"name": "Feedback", "slug": "feedback-test"})
    ds_id = ds.json()["id"]
    r = await client.get(f"/v1/datasets/{ds_id}/feedback-summary")
    assert r.status_code == 200
    d = r.json()
    assert d["dataset_id"] == ds_id
    assert "total_alerts" in d
    assert "important" in d
    assert "noise" in d
    assert "by_alert_type" in d
    assert "importance_score" in d
    assert "recommendations" in d


@pytest.mark.asyncio
async def test_legal_hold_status(client: AsyncClient):
    ds = await client.post("/v1/datasets", json={"name": "LH", "slug": "legal-hold-test"})
    ds_id = ds.json()["id"]
    r = await client.get(f"/v1/datasets/{ds_id}/legal-hold")
    assert r.status_code == 200
    assert r.json()["legal_hold"] is False


@pytest.mark.asyncio
async def test_legal_hold_enable_disable(client: AsyncClient):
    ds = await client.post("/v1/datasets", json={"name": "LH2", "slug": "legal-hold-2"})
    ds_id = ds.json()["id"]
    r = await client.post(f"/v1/datasets/{ds_id}/legal-hold", json={"enabled": True, "reason": "Litigation"})
    assert r.status_code == 200
    assert r.json()["enabled"] is True

    r2 = await client.get(f"/v1/datasets/{ds_id}/legal-hold")
    assert r2.json()["legal_hold"] is True

    del_resp = await client.delete(f"/v1/datasets/{ds_id}")
    assert del_resp.status_code == 403

    patch_resp = await client.patch(f"/v1/datasets/{ds_id}", json={"name": "Modified"})
    assert patch_resp.status_code == 403

    await client.post(f"/v1/datasets/{ds_id}/legal-hold", json={"enabled": False})
