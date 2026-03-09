"""Integration tests for the REST API."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


# ---- helpers ----

async def _create_dataset(client, slug="test-ds"):
    r = await client.post("/v1/datasets", json={"name": f"DS {slug}", "slug": slug})
    return r.json()["id"]


@pytest.mark.asyncio
async def test_health(client: AsyncClient):
    resp = await client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert "version" in data


@pytest.mark.asyncio
async def test_create_dataset(client: AsyncClient):
    resp = await client.post("/v1/datasets", json={
        "name": "Test Dataset",
        "slug": "test-dataset",
        "description": "A test dataset",
    })
    assert resp.status_code == 201
    data = resp.json()
    assert data["name"] == "Test Dataset"
    assert data["slug"] == "test-dataset"
    assert data["id"].startswith("ds_")


@pytest.mark.asyncio
async def test_list_datasets(client: AsyncClient):
    await client.post("/v1/datasets", json={"name": "DS1", "slug": "ds1"})
    await client.post("/v1/datasets", json={"name": "DS2", "slug": "ds2"})
    resp = await client.get("/v1/datasets")
    assert resp.status_code == 200
    data = resp.json()
    assert "items" in data
    assert "total" in data
    assert len(data["items"]) >= 2
    assert data["total"] >= 2


@pytest.mark.asyncio
async def test_get_dataset(client: AsyncClient):
    create = await client.post("/v1/datasets", json={"name": "Get Me", "slug": "get-me"})
    ds_id = create.json()["id"]
    resp = await client.get(f"/v1/datasets/{ds_id}")
    assert resp.status_code == 200
    assert resp.json()["id"] == ds_id


@pytest.mark.asyncio
async def test_update_dataset(client: AsyncClient):
    create = await client.post("/v1/datasets", json={"name": "Old", "slug": "update-me"})
    ds_id = create.json()["id"]
    resp = await client.patch(f"/v1/datasets/{ds_id}", json={"name": "New"})
    assert resp.status_code == 200
    assert resp.json()["name"] == "New"


@pytest.mark.asyncio
async def test_delete_dataset(client: AsyncClient):
    create = await client.post("/v1/datasets", json={"name": "Del", "slug": "delete-me"})
    ds_id = create.json()["id"]
    resp = await client.delete(f"/v1/datasets/{ds_id}")
    assert resp.status_code == 204
    resp2 = await client.get(f"/v1/datasets/{ds_id}")
    assert resp2.status_code == 404


@pytest.mark.asyncio
async def test_create_source(client: AsyncClient):
    resp = await client.post("/v1/sources", json={
        "type": "http_url",
        "config": {"url": "https://example.com/data"},
    })
    assert resp.status_code == 201
    data = resp.json()
    assert data["type"] == "http_url"
    assert data["id"].startswith("src_")


@pytest.mark.asyncio
async def test_create_pipeline(client: AsyncClient):
    resp = await client.post("/v1/pipelines", json={
        "name": "Test Pipeline",
        "spec": {
            "steps": [
                {"type": "fetch", "engine": "http"},
                {"type": "parse", "format": "json"},
                {"type": "output", "formats": ["json"]},
            ],
        },
    })
    assert resp.status_code == 201
    data = resp.json()
    assert data["version"] == 1
    assert data["spec_sha256"]


@pytest.mark.asyncio
async def test_pipeline_versioning(client: AsyncClient):
    r1 = await client.post("/v1/pipelines", json={
        "pipeline_id": "pl_test_ver",
        "name": "V1",
        "spec": {"steps": [{"type": "fetch"}]},
    })
    assert r1.json()["version"] == 1

    r2 = await client.post("/v1/pipelines", json={
        "pipeline_id": "pl_test_ver",
        "name": "V2",
        "spec": {"steps": [{"type": "fetch"}, {"type": "parse", "format": "json"}]},
    })
    assert r2.json()["version"] == 2


@pytest.mark.asyncio
async def test_bind_and_trigger_run(client: AsyncClient):
    ds = await client.post("/v1/datasets", json={"name": "RunDS", "slug": "run-ds"})
    ds_id = ds.json()["id"]

    src = await client.post("/v1/sources", json={
        "type": "http_url",
        "config": {"url": "https://example.com"},
    })
    src_id = src.json()["id"]

    pl = await client.post("/v1/pipelines", json={
        "name": "RunPL",
        "spec": {"steps": [{"type": "fetch"}, {"type": "parse", "format": "json"}, {"type": "output", "formats": ["json"]}]},
    })
    pl_id = pl.json()["id"]

    bind = await client.post(f"/v1/datasets/{ds_id}/bind", json={
        "source_id": src_id,
        "pipeline_id": pl_id,
        "pipeline_version": 1,
    })
    assert bind.status_code == 200

    run = await client.post(f"/v1/datasets/{ds_id}/runs", json={})
    assert run.status_code == 202
    assert run.json()["status"] == "queued"
    assert run.json()["run_id"].startswith("run_")


@pytest.mark.asyncio
async def test_search_returns_200_and_structure(client: AsyncClient):
    """GET /v1/search returns items and total."""
    resp = await client.get("/v1/search")
    assert resp.status_code == 200
    data = resp.json()
    assert "items" in data
    assert "total" in data
    assert isinstance(data["items"], list)
    assert isinstance(data["total"], int)


@pytest.mark.asyncio
async def test_search_filter_by_dataset_slug(client: AsyncClient):
    """Search with dataset_slug filter."""
    await client.post("/v1/datasets", json={"name": "SearchDS", "slug": "search-ds"})
    resp = await client.get("/v1/search", params={"dataset_slug": "search-ds"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] >= 0
    for item in data["items"]:
        assert item["dataset_slug"] == "search-ds"


# =============== Dashboard UI ===============

@pytest.mark.asyncio
async def test_dashboard_returns_html(client: AsyncClient):
    resp = await client.get("/")
    assert resp.status_code == 200
    assert "TraceAPI Dashboard" in resp.text
    assert "/v1/search" in resp.text
    assert "/v1/auto" in resp.text


# =============== Webhooks ===============

@pytest.mark.asyncio
async def test_webhook_crud(client: AsyncClient):
    r = await client.post("/v1/webhooks", json={"url": "https://example.com/hook"})
    assert r.status_code == 201
    wh = r.json()
    assert wh["url"] == "https://example.com/hook"
    assert wh["enabled"] is True

    lst = await client.get("/v1/webhooks")
    assert lst.status_code == 200
    items = lst.json().get("items", lst.json()) if isinstance(lst.json(), dict) else lst.json()
    assert any(w["id"] == wh["id"] for w in items)

    d = await client.delete(f"/v1/webhooks/{wh['id']}")
    assert d.status_code == 204


# =============== Alerts ===============

@pytest.mark.asyncio
async def test_alerts_summary(client: AsyncClient):
    r = await client.get("/v1/alerts/summary")
    assert r.status_code == 200
    d = r.json()
    assert "total" in d
    assert "unacknowledged" in d
    assert "by_severity" in d


@pytest.mark.asyncio
async def test_alerts_list(client: AsyncClient):
    r = await client.get("/v1/alerts")
    assert r.status_code == 200
    d = r.json()
    assert "items" in d
    assert "total" in d
    assert isinstance(d["items"], list)


@pytest.mark.asyncio
async def test_alert_feedback(client: AsyncClient, app):
    """Test alert feedback (important/noise) - requires an alert to exist."""
    from traceapi.core.alerting import create_alert
    from traceapi.store.db import get_session

    ds = await client.post("/v1/datasets", json={"name": "FB", "slug": "fb-test"})
    ds_id = ds.json()["id"]

    async with get_session() as db:
        aid = await create_alert(db, dataset_id=ds_id, alert_type="change", severity="info", title="Test change")
    # Session commits on exit

    r = await client.post(f"/v1/alerts/{aid}/feedback", json={"rating": "important"})
    assert r.status_code == 200
    assert r.json()["rating"] == "important"

    r2 = await client.post("/v1/alerts/alert_nonexistent/feedback", json={"rating": "noise"})
    assert r2.status_code == 404


# =============== Auto-detect (unit) ===============

def test_auto_detect_json():
    from traceapi.core.auto_detect import detect_pipeline_spec, slugify_url
    body = b'{"data": [{"id": 1, "name": "foo"}, {"id": 2, "name": "bar"}]}'
    det = detect_pipeline_spec("application/json", body, "https://api.example.com/v1/items")
    assert det["detected_type"] == "json_api"
    assert det["parse_format"] == "json"
    assert det["jsonpath"] == "$.data"
    assert "id" in det["sample_fields"]


def test_auto_detect_html():
    from traceapi.core.auto_detect import detect_pipeline_spec
    body = b"<html><body><table><tr><th>A</th></tr><tr><td>1</td></tr></table></body></html>"
    det = detect_pipeline_spec("text/html", body, "https://example.com/prices")
    assert det["detected_type"] == "html_page"
    assert det["parse_format"] == "html_table"


def test_slugify_url():
    from traceapi.core.auto_detect import slugify_url
    assert slugify_url("https://www.example.com/api/v1/prices") == "example-com-api-v1-prices"
    assert slugify_url("https://api.stock.com") == "api-stock-com"
