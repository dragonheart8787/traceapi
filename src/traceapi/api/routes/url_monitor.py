"""G1: URL → Monitor Demo — sandbox + public sources only, share link."""

from __future__ import annotations

import json
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from traceapi.api.deps import CasDep, DbDep

router = APIRouter(prefix="/v1/demo", tags=["demo"])


class UrlMonitorRequest(BaseModel):
    url: str


ALLOWED_PUBLIC_PREFIXES = (
    "https://example.com/",
    "https://httpbin.org/",
    "https://api.github.com/",
)


def _is_public_allowed(url: str) -> bool:
    try:
        p = urlparse(url)
        if p.scheme != "https":
            return False
        netloc = p.netloc.lower()
        for prefix in ALLOWED_PUBLIC_PREFIXES:
            pref = urlparse(prefix).netloc.lower()
            if netloc == pref or netloc.endswith("." + pref):
                return True
        return False
    except Exception:
        return False


@router.post("/url-to-monitor")
async def create_demo_monitor(body: UrlMonitorRequest, db: DbDep, cas: CasDep):
    """G1: Create a monitor from URL (sandbox, public sources only). Returns share link."""
    url = body.url
    if not _is_public_allowed(url):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "URL not in public allowlist. Use HTTPS and allowed domains: example.com, httpbin.org, api.github.com",
        )

    from sqlalchemy import select
    from traceapi.core.ids import dataset_id, pipeline_id, source_id
    from traceapi.store.models import Dataset, DatasetBinding, Pipeline, Source
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc).isoformat()
    ds_id = dataset_id()
    src_id = source_id()

    pl_result = await db.execute(select(Pipeline).limit(1))
    pl = pl_result.scalar_one_or_none()
    if not pl:
        pl_id = pipeline_id()
        from traceapi.core.hashing import sha256_str, canonical_json
        default_spec = {"steps": [{"type": "fetch", "engine": "http"}, {"type": "snapshot"}, {"type": "parse", "format": "json"}, {"type": "diff", "enabled": True}]}
        spec_json = json.dumps(default_spec)
        spec_sha256 = sha256_str(canonical_json(default_spec))
        db.add(Pipeline(id=pl_id, version=1, name="default", spec_json=spec_json, spec_sha256=spec_sha256, created_at=now))
        await db.flush()
        pl_id, pl_ver = pl_id, 1
    else:
        pl_id, pl_ver = pl.id, pl.version

    db.add(Source(id=src_id, type="http", config_json=json.dumps({"url": url}), created_at=now))
    db.add(Dataset(
        id=ds_id,
        name=f"Demo: {url[:50]}",
        slug=f"demo-{ds_id[:8]}",
        description=json.dumps({"demo": True, "source_url": url}),
        created_at=now,
        updated_at=now,
    ))
    db.add(DatasetBinding(
        dataset_id=ds_id,
        source_id=src_id,
        pipeline_id=pl_id,
        pipeline_version=pl_ver,
        active=1,
        created_at=now,
    ))
    await db.flush()

    share_id = f"share_{ds_id[:12]}"
    return {
        "dataset_id": ds_id,
        "share_link": f"/v1/demo/share/{share_id}",
        "url": url,
        "status": "created",
    }
