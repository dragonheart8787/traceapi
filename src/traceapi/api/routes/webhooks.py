"""Webhook + Alert management routes."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, select, update

from traceapi.api.deps import AuthDep, DbDep
from traceapi.core.ids import webhook_id
from traceapi.store.models import Alert, Webhook

router = APIRouter(prefix="/v1/webhooks", tags=["webhooks"])


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class WebhookCreate(BaseModel):
    url: str
    dataset_id: str | None = None
    events: str = "change,drift,failure"
    secret: str | None = None


class WebhookOut(BaseModel):
    id: str
    url: str
    dataset_id: str | None
    events: str
    enabled: bool
    created_at: str


class AlertFeedbackBody(BaseModel):
    rating: str  # "important" | "noise"


class AlertOut(BaseModel):
    id: str
    dataset_id: str
    run_id: str | None
    proof_id: str | None
    alert_type: str
    severity: str
    title: str
    detail: str | None
    acknowledged: bool
    feedback: str | None = None
    created_at: str


class AlertSummary(BaseModel):
    total: int
    unacknowledged: int
    by_severity: dict[str, int]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_webhook(body: WebhookCreate, db: DbDep, auth: AuthDep) -> WebhookOut:
    wh = Webhook(
        id=webhook_id(), url=body.url, dataset_id=body.dataset_id,
        events=body.events, secret=body.secret, enabled=1, created_at=_now_iso(),
    )
    db.add(wh)
    await db.flush()
    return WebhookOut(
        id=wh.id, url=wh.url, dataset_id=wh.dataset_id,
        events=wh.events, enabled=True, created_at=wh.created_at,
    )


@router.get("")
async def list_webhooks(
    db: DbDep, auth: AuthDep,
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    from sqlalchemy import func
    total_r = await db.execute(select(func.count()).select_from(Webhook))
    total = total_r.scalar() or 0
    result = await db.execute(
        select(Webhook)
        .order_by(Webhook.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    items = [
        WebhookOut(id=w.id, url=w.url, dataset_id=w.dataset_id,
                   events=w.events, enabled=bool(w.enabled), created_at=w.created_at)
        for w in result.scalars().all()
    ]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.delete("/{webhook_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_webhook(webhook_id: str, db: DbDep, auth: AuthDep):
    wh = await db.get(Webhook, webhook_id)
    if not wh:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Webhook not found")
    await db.delete(wh)


# =============== Alerts ===============

alerts_router = APIRouter(prefix="/v1/alerts", tags=["alerts"])


@alerts_router.get("")
async def list_alerts(
    db: DbDep, auth: AuthDep,
    dataset_id: str | None = Query(None),
    unread: bool = Query(False),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    from sqlalchemy import func
    cnt_q = select(func.count()).select_from(Alert)
    q = select(Alert)
    if dataset_id:
        cnt_q = cnt_q.where(Alert.dataset_id == dataset_id)
        q = q.where(Alert.dataset_id == dataset_id)
    if unread:
        cnt_q = cnt_q.where(Alert.acknowledged == 0)
        q = q.where(Alert.acknowledged == 0)
    total_r = await db.execute(cnt_q)
    total = total_r.scalar() or 0
    q = q.order_by(Alert.created_at.desc()).limit(limit).offset(offset)
    result = await db.execute(q)
    items = [
        AlertOut(
            id=a.id, dataset_id=a.dataset_id, run_id=a.run_id, proof_id=a.proof_id,
            alert_type=a.alert_type, severity=a.severity, title=a.title,
            detail=a.detail, acknowledged=bool(a.acknowledged), feedback=getattr(a, "feedback", None),
            created_at=a.created_at,
        )
        for a in result.scalars().all()
    ]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@alerts_router.get("/summary")
async def alert_summary(db: DbDep, auth: AuthDep) -> AlertSummary:
    total_r = await db.execute(select(func.count()).select_from(Alert))
    total = total_r.scalar() or 0
    unack_r = await db.execute(select(func.count()).select_from(Alert).where(Alert.acknowledged == 0))
    unack = unack_r.scalar() or 0

    by_sev: dict[str, int] = {}
    for sev in ("info", "warning", "critical"):
        cnt_r = await db.execute(select(func.count()).select_from(Alert).where(Alert.severity == sev))
        by_sev[sev] = cnt_r.scalar() or 0

    return AlertSummary(total=total, unacknowledged=unack, by_severity=by_sev)


@alerts_router.post("/{alert_id}/ack", status_code=status.HTTP_200_OK)
async def acknowledge_alert(alert_id: str, db: DbDep, auth: AuthDep) -> dict[str, str]:
    a = await db.get(Alert, alert_id)
    if not a:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Alert not found")
    a.acknowledged = 1
    return {"status": "acknowledged"}


@alerts_router.post("/ack-all", status_code=status.HTTP_200_OK)
async def acknowledge_all(db: DbDep, auth: AuthDep) -> dict[str, int]:
    result = await db.execute(
        update(Alert).where(Alert.acknowledged == 0).values(acknowledged=1)
    )
    return {"acknowledged": result.rowcount}


@alerts_router.post("/{alert_id}/feedback", status_code=status.HTTP_200_OK)
async def alert_feedback(alert_id: str, body: AlertFeedbackBody, db: DbDep, auth: AuthDep) -> dict[str, str]:
    """Record user feedback: important (cared) or noise (should be filtered)."""
    a = await db.get(Alert, alert_id)
    if not a:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Alert not found")
    if body.rating not in ("important", "noise"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "rating must be 'important' or 'noise'")
    a.feedback = body.rating
    a.acknowledged = 1  # Mark as seen
    return {"status": "recorded", "rating": body.rating}
