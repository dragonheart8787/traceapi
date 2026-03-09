"""Evidence Network — proof endorsement / cross-reference routes."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import func, select

from traceapi.api.deps import AuthDep, DbDep
from traceapi.core.ids import endorsement_id
from traceapi.store.models import Endorsement, Proof

router = APIRouter(prefix="/v1/proofs", tags=["evidence-network"])


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class EndorseRequest(BaseModel):
    endorser_key: str
    endorser_name: str | None = None
    signature: str
    comment: str | None = None


class EndorsementOut(BaseModel):
    id: str
    proof_id: str
    endorser_key: str
    endorser_name: str | None
    signature: str
    comment: str | None
    trust_score: float
    created_at: str


class TrustInfo(BaseModel):
    proof_id: str
    proof_sha256: str
    endorsement_count: int
    avg_trust_score: float
    endorsements: list[EndorsementOut]


@router.post("/{proof_id}/endorse", status_code=status.HTTP_201_CREATED)
async def endorse_proof(
    proof_id: str, body: EndorseRequest, db: DbDep, auth: AuthDep,
) -> EndorsementOut:
    """Add an endorsement to a proof (multi-party trust)."""
    proof = await db.get(Proof, proof_id)
    if not proof:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Proof not found")

    end = Endorsement(
        id=endorsement_id(),
        proof_id=proof_id,
        endorser_key=body.endorser_key,
        endorser_name=body.endorser_name,
        signature=body.signature,
        comment=body.comment,
        trust_score="1.0",
        created_at=_now_iso(),
    )
    db.add(end)
    await db.flush()
    return EndorsementOut(
        id=end.id, proof_id=end.proof_id, endorser_key=end.endorser_key,
        endorser_name=end.endorser_name, signature=end.signature,
        comment=end.comment, trust_score=1.0, created_at=end.created_at,
    )


@router.get("/{proof_id}/trust")
async def proof_trust(proof_id: str, db: DbDep, auth: AuthDep) -> TrustInfo:
    """Get trust info for a proof including all endorsements."""
    proof = await db.get(Proof, proof_id)
    if not proof:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Proof not found")

    result = await db.execute(
        select(Endorsement)
        .where(Endorsement.proof_id == proof_id)
        .order_by(Endorsement.created_at.desc())
    )
    ends = result.scalars().all()

    endorsements = [
        EndorsementOut(
            id=e.id, proof_id=e.proof_id, endorser_key=e.endorser_key,
            endorser_name=e.endorser_name, signature=e.signature,
            comment=e.comment, trust_score=float(e.trust_score),
            created_at=e.created_at,
        )
        for e in ends
    ]
    avg = sum(float(e.trust_score) for e in ends) / len(ends) if ends else 0.0

    return TrustInfo(
        proof_id=proof_id,
        proof_sha256=proof.proof_sha256,
        endorsement_count=len(ends),
        avg_trust_score=round(avg, 2),
        endorsements=endorsements,
    )
