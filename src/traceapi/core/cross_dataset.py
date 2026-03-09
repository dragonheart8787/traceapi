"""Cross-Dataset Correlation — compare consistency, find anomaly source.

When multiple datasets monitor the same entity (e.g. same URL/source):
  - Compare output consistency across datasets
  - Find which source is the outlier when they diverge
  - Build a simple trust ranking (triangulation)
"""

from __future__ import annotations

from typing import Any


def _normalize_source_key(source_config: dict) -> str | None:
    url = source_config.get("url", "")
    if isinstance(url, str) and url.startswith("http"):
        from urllib.parse import urlparse
        p = urlparse(url)
        return f"{p.scheme}://{p.netloc}{p.path.rstrip('/')}" if p.netloc else None
    return None


async def correlate_datasets(
    db: Any,
    cas: Any,
    dataset_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Find datasets that monitor the same source and compare consistency."""
    from sqlalchemy import select
    from traceapi.store.models import Artifact, Dataset, DatasetBinding, Run, Source

    if not dataset_ids:
        all_ds = await db.execute(select(Dataset))
        dataset_ids = [d.id for d in all_ds.scalars().all()]

    source_to_datasets: dict[str, list[str]] = {}
    for ds_id in dataset_ids:
        binding = await db.execute(
            select(DatasetBinding).where(DatasetBinding.dataset_id == ds_id)
        )
        b = binding.scalar_one_or_none()
        if not b:
            continue
        src = await db.get(Source, b.source_id)
        if not src:
            continue
        try:
            import json
            cfg = json.loads(src.config_json)
        except Exception:
            continue
        key = _normalize_source_key(cfg)
        if key:
            source_to_datasets.setdefault(key, []).append(ds_id)

    correlations: list[dict[str, Any]] = []
    for source_key, ds_list in source_to_datasets.items():
        if len(ds_list) < 2:
            continue
        # Get latest proof/output per dataset
        results: list[tuple[str, str, bytes | None]] = []
        for ds_id in ds_list:
            run_q = await db.execute(
                select(Run)
                .where(Run.dataset_id == ds_id, Run.status == "success")
                .order_by(Run.started_at.desc())
                .limit(1)
            )
            run = run_q.scalar_one_or_none()
            if not run:
                results.append((ds_id, "", None))
                continue
            art_q = await db.execute(
                select(Artifact).where(Artifact.run_id == run.id, Artifact.type == "json").limit(1)
            )
            art = art_q.scalar_one_or_none()
            raw = cas.get(art.sha256) if art else None  # type: ignore[union-attr]
            results.append((ds_id, run.id, raw))

        # Compare outputs (simplified: hash equality)
        import hashlib
        hashes = [hashlib.sha256(r[2]).hexdigest() if r[2] else "" for r in results]
        unique_hashes = set(h for h in hashes if h)
        consistent = len(unique_hashes) <= 1
        outlier = None
        if len(unique_hashes) > 1:
            from collections import Counter
            cnt = Counter(hashes)
            minority_hash = min(cnt, key=cnt.get)
            for i, h in enumerate(hashes):
                if h == minority_hash:
                    outlier = ds_list[i]
                    break

        correlations.append({
            "source": source_key,
            "datasets": ds_list,
            "consistent": consistent,
            "outlier_dataset_id": outlier,
            "unique_output_count": len(unique_hashes),
        })

    # B3: Mark outlier as low-trust / possibly blocked
    for c in correlations:
        if c.get("outlier_dataset_id"):
            c["outlier_trust"] = "low"
            c["outlier_reason"] = "Single-source divergence; possibly blocked or rate-limited"

    return {
        "correlated_groups": correlations,
        "total_groups": len(correlations),
    }
