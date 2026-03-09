"""D2: Proof Transparency Log — append-only index to prevent stealth deletion."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def append_proof_log(
    db: Any,
    proof_id: str,
    proof_sha256: str,
    run_id: str,
    dataset_id: str,
) -> None:
    """Append a proof to the transparency log (called when proof is created)."""
    from traceapi.store.models import ProofLog

    db.add(ProofLog(
        proof_id=proof_id,
        proof_sha256=proof_sha256,
        run_id=run_id,
        dataset_id=dataset_id,
        logged_at=_now_iso(),
    ))


async def list_proof_log(
    db: Any,
    dataset_id: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """List proofs in transparency log (append-only order)."""
    from sqlalchemy import select
    from traceapi.store.models import ProofLog

    q = select(ProofLog).order_by(ProofLog.seq.desc()).limit(limit).offset(offset)
    if dataset_id:
        q = q.where(ProofLog.dataset_id == dataset_id)
    r = await db.execute(q)
    rows = r.scalars().all()
    return [
        {
            "seq": x.seq,
            "proof_id": x.proof_id,
            "proof_sha256": x.proof_sha256,
            "run_id": x.run_id,
            "dataset_id": x.dataset_id,
            "logged_at": x.logged_at,
        }
        for x in rows
    ]
