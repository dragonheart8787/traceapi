"""Alerting helpers — create alerts and fire webhooks on change events."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

import httpx

from traceapi.core.ids import alert_id

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def create_alert(
    db: Any,
    *,
    dataset_id: str,
    run_id: str | None = None,
    proof_id: str | None = None,
    alert_type: str,
    severity: str = "info",
    title: str,
    detail: str | None = None,
) -> str:
    """Insert an Alert record and return its id."""
    from traceapi.store.models import Alert

    aid = alert_id()
    db.add(Alert(
        id=aid, dataset_id=dataset_id, run_id=run_id, proof_id=proof_id,
        alert_type=alert_type, severity=severity, title=title,
        detail=detail, acknowledged=0, created_at=_now_iso(),
    ))
    return aid


async def fire_webhooks(
    db: Any,
    *,
    dataset_id: str,
    event: str,
    payload: dict[str, Any],
) -> None:
    """Find matching webhooks and POST the payload (best-effort, non-blocking)."""
    from sqlalchemy import select
    from traceapi.store.models import Webhook

    result = await db.execute(
        select(Webhook).where(Webhook.enabled == 1)
    )
    webhooks = result.scalars().all()

    for wh in webhooks:
        if wh.dataset_id and wh.dataset_id != dataset_id:
            continue
        events = {e.strip() for e in (wh.events or "").split(",")}
        if event not in events:
            continue
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                await client.post(
                    wh.url,
                    json={"event": event, "dataset_id": dataset_id, **payload},
                    headers={"X-TraceAPI-Event": event},
                )
        except Exception as exc:
            logger.warning("Webhook %s failed: %s", wh.id, exc)
