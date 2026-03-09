"""Reputation System — global trust, org identity, proof publishing history.

Extends RBAC + endorsement with:
  - Long-term trust score per endorser
  - Org vs individual distinction
  - Proof publishing history as reputation signal
"""

from __future__ import annotations

from typing import Any


async def get_endorser_reputation(db: Any, endorser_key: str) -> dict[str, Any]:
    """Aggregate reputation for an endorser across all proofs."""
    from sqlalchemy import func, select
    from traceapi.store.models import Endorsement, Proof

    end_q = await db.execute(
        select(Endorsement, Proof)
        .join(Proof, Endorsement.proof_id == Proof.id)
        .where(Endorsement.endorser_key == endorser_key)
    )
    rows = end_q.all()
    if not rows:
        return {
            "endorser_key": endorser_key,
            "endorsement_count": 0,
            "avg_trust_score": 0.0,
            "proofs_endorsed": [],
        }

    total_score = sum(float(e.trust_score) for e, _ in rows)
    proofs = list({p.id for _, p in rows})
    return {
        "endorser_key": endorser_key,
        "endorsement_count": len(rows),
        "avg_trust_score": round(total_score / len(rows), 2),
        "proofs_endorsed": proofs[:20],
    }


async def list_reputation_rankings(db: Any, limit: int = 20) -> dict[str, Any]:
    """Global reputation ranking by endorsement count and avg trust."""
    from sqlalchemy import func, select
    from traceapi.store.models import Endorsement

    q = (
        select(Endorsement.endorser_key, Endorsement.endorser_name, func.count().label("cnt"))
        .group_by(Endorsement.endorser_key, Endorsement.endorser_name)
        .order_by(func.count().desc())
        .limit(limit)
    )
    result = await db.execute(q)
    rows = result.all()

    rankings = []
    for r in rows:
        avg_q = await db.execute(
            select(Endorsement.trust_score).where(Endorsement.endorser_key == r[0])
        )
        scores = [float(s[0] or 1) for s in avg_q.all()]
        avg_ts = sum(scores) / len(scores) if scores else 0
        rankings.append({
            "endorser_key": r[0],
            "endorser_name": r[1],
            "endorsement_count": r[2],
            "avg_trust_score": round(avg_ts, 2),
        })
    return {"rankings": rankings}
