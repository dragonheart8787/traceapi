"""Worker executor — lease-based, retry-aware, quota-enforced pipeline runner."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select, and_, or_

from traceapi.config import settings
from traceapi.core.errors import get_error_spec, classify_http_error, TraceAPIError
from traceapi.core.hashing import canonical_json, sha256_bytes
from traceapi.core.ids import artifact_id, schema_id
from traceapi.core.schema_drift import compute_schema_diff, infer_schema_from_rows, schema_sha256
from traceapi.engine.pipeline_spec import parse_pipeline_spec
from traceapi.engine.runner import execute_pipeline
from traceapi.engine.runner_segments import (
    IOSegmentResult,
    CPUSegmentInput,
    execute_pipeline_io_segment,
    execute_pipeline_cpu_segment,
)
from traceapi.store.db import get_session, init_db
from traceapi.store.models import (
    Artifact,
    Dataset,
    DatasetBinding,
    DatasetSchema,
    Pipeline,
    Proof,
    Run,
    RunStep,
    Snapshot,
    Source,
)

logger = logging.getLogger(__name__)

_worker_id: str = ""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _now_plus(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


async def _try_lease_run(run_id: str, worker_id: str) -> bool:
    """Attempt to lease a run using optimistic locking."""
    async with get_session() as db:
        run = await db.get(Run, run_id)
        if not run:
            return False
        now = _now_iso()
        if run.status == "queued":
            run.status = "leased"
            run.lease_owner = worker_id
            run.lease_expires_at = _now_plus(settings.worker_lease_duration_s)
            run.started_at = now
            return True
        if run.status == "leased" and run.lease_expires_at:
            if run.lease_expires_at < now:
                logger.warning("Reclaiming expired lease on run %s from %s", run_id, run.lease_owner)
                run.lease_owner = worker_id
                run.lease_expires_at = _now_plus(settings.worker_lease_duration_s)
                return True
        return False


async def _mark_failed(run_id: str, error_code: str, error_detail: str) -> None:
    async with get_session() as db:
        run = await db.get(Run, run_id)
        if run:
            spec = get_error_spec(error_code)
            if spec.retryable and run.retry_count < run.max_retries:
                run.status = "queued"
                run.retry_count += 1
                run.error_code = error_code
                run.error_detail = error_detail
                run.lease_owner = None
                run.lease_expires_at = None
                logger.info("Run %s will retry (%d/%d): %s", run_id, run.retry_count, run.max_retries, error_code)
            else:
                run.status = "failed"
                run.error_code = error_code
                run.error_detail = error_detail
                run.finished_at = _now_iso()
                run.lease_owner = None
                run.lease_expires_at = None
                try:
                    from traceapi.core.metrics import record_run
                    duration_sec = 0.0
                    if run.started_at:
                        try:
                            t0 = datetime.fromisoformat(run.started_at.replace("Z", "+00:00"))
                            t1 = datetime.fromisoformat(run.finished_at.replace("Z", "+00:00"))
                            duration_sec = (t1 - t0).total_seconds()
                        except Exception:
                            pass
                    record_run("failed", duration_sec)
                except Exception:
                    pass


async def _process_run(run_id: str) -> None:
    """Execute a single leased run with full error handling and retry logic."""
    from traceapi.core.cas_backend import create_cas
    cas = create_cas(immutable=settings.storage_immutable)

    async with get_session() as db:
        run = await db.get(Run, run_id)
        if not run or run.status != "leased":
            return

        run.status = "running"
        await db.flush()

        binding_result = await db.execute(
            select(DatasetBinding).where(DatasetBinding.dataset_id == run.dataset_id)
        )
        binding = binding_result.scalar_one_or_none()
        if not binding:
            await _mark_failed(run_id, "NO_BINDING", "Dataset has no source/pipeline binding")
            return

        source = await db.get(Source, binding.source_id)
        if not source:
            await _mark_failed(run_id, "NO_SOURCE", "Source not found")
            return

        pl_result = await db.execute(
            select(Pipeline).where(
                Pipeline.id == run.pipeline_id, Pipeline.version == run.pipeline_version
            )
        )
        pl = pl_result.scalar_one_or_none()
        if not pl:
            await _mark_failed(run_id, "NO_PIPELINE", "Pipeline version not found")
            return

        source_config = json.loads(source.config_json)
        source_url = source_config.get("url", "")
        if not source_url:
            await _mark_failed(run_id, "NO_URL", "Source config has no 'url' field")
            return

        spec = parse_pipeline_spec(pl.spec_json)

        fetch_cache_hint = None
        try:
            from traceapi.core.fetch_cache import get_fetch_cache
            fetch_cache_hint = await get_fetch_cache(binding.source_id)
        except Exception:
            pass

        prev_run_result = await db.execute(
            select(Run)
            .where(Run.dataset_id == run.dataset_id, Run.status == "success", Run.id != run.id)
            .order_by(Run.started_at.desc())
            .limit(1)
        )
        prev_run = prev_run_result.scalar_one_or_none()
        previous_output = None
        previous_run_info = None
        if prev_run:
            prev_snap = await db.get(Snapshot, prev_run.snapshot_id) if prev_run.snapshot_id else None
            if prev_snap:
                previous_run_info = {
                    "snapshot_id": prev_snap.id,
                    "raw_sha256": prev_snap.raw_sha256,
                    "normalized_sha256": prev_snap.normalized_sha256,
                    "raw_ref": prev_snap.raw_ref,
                    "headers_json": prev_snap.headers_json or "{}",
                }
            prev_art_result = await db.execute(
                select(Artifact).where(Artifact.run_id == prev_run.id, Artifact.type == "json").limit(1)
            )
            prev_art = prev_art_result.scalar_one_or_none()
            if prev_art:
                raw = cas.get(prev_art.sha256)
                if raw:
                    previous_output = json.loads(raw)

        # Load ignore rules for noise filtering
        ds_obj = await db.get(Dataset, run.dataset_id)
        ds_ignore_rules = None
        if ds_obj and ds_obj.ignore_rules:
            try:
                ds_ignore_rules = json.loads(ds_obj.ignore_rules)
            except Exception:
                pass

    # Execute pipeline with watchdog timeout
    try:
        result = await asyncio.wait_for(
            execute_pipeline(
                source_url=source_url, spec=spec, cas=cas,
                previous_output=previous_output, ignore_rules=ds_ignore_rules,
                source_id=binding.source_id,
                fetch_cache_hint=fetch_cache_hint,
                previous_run_info=previous_run_info,
            ),
            timeout=settings.run_max_duration_ms / 1000,
        )
    except asyncio.TimeoutError:
        await _mark_failed(run_id, "RUN_TIMEOUT", f"Pipeline exceeded {settings.run_max_duration_ms}ms")
        return
    except TraceAPIError as exc:
        await _mark_failed(run_id, exc.code, exc.detail)
        return
    except Exception as exc:
        error_code = type(exc).__name__
        if "timeout" in str(exc).lower():
            error_code = "FETCH_TIMEOUT"
        elif "SSRF" in type(exc).__name__:
            error_code = "FETCH_BLOCKED"
        await _mark_failed(run_id, error_code, str(exc))
        logger.error("Run %s failed: %s", run_id, exc, exc_info=True)
        return

    if result.status == "failed":
        await _mark_failed(run_id, result.error_code or "UNKNOWN", result.error_detail or "")
        return

    # Persist results
    async with get_session() as db:
        run = await db.get(Run, run_id)
        if not run:
            return

        now = _now_iso()

        if result.status != "cached":
            snap = Snapshot(
                id=result.snapshot_id,
                source_id=binding.source_id,
                captured_at=now,
                raw_sha256=result.snapshot_raw_sha256,
                normalized_sha256=result.snapshot_normalized_sha256,
                raw_ref=result.snapshot_raw_ref,
                headers_json=result.snapshot_headers_json,
                fetch_meta_json=result.snapshot_fetch_meta_json,
            )
            db.add(snap)

        run.snapshot_id = result.snapshot_id
        run.status = result.status
        run.finished_at = now
        run.error_code = result.error_code
        run.error_detail = result.error_detail
        run.run_sha256 = result.run_sha256
        run.lease_owner = None
        run.lease_expires_at = None

        step_rows = []
        for sr in result.steps:
            duration_ms = None
            if sr.started_at and sr.finished_at:
                try:
                    t0 = datetime.fromisoformat(sr.started_at)
                    t1 = datetime.fromisoformat(sr.finished_at)
                    duration_ms = int((t1 - t0).total_seconds() * 1000)
                except Exception:
                    pass
            step_rows.append({
                "run_id": run_id, "idx": sr.idx, "step_name": sr.step_name,
                "input_sha256": sr.input_sha256, "output_sha256": sr.output_sha256,
                "logs_sha256": sr.logs_sha256, "status": sr.status,
                "started_at": sr.started_at, "finished_at": sr.finished_at,
                "duration_ms": duration_ms, "bytes_processed": 0,
            })
        if step_rows:
            await db.run_sync(lambda s: s.bulk_insert_mappings(RunStep, step_rows))

        artifact_rows = []
        total_bytes = 0
        for ar in result.artifacts:
            if total_bytes + ar.size_bytes > settings.run_max_bytes:
                logger.warning("Run %s: artifact limit reached, skipping remaining", run_id)
                break
            if len(artifact_rows) >= settings.run_max_artifacts:
                break
            total_bytes += ar.size_bytes
            artifact_rows.append({
                "id": ar.id, "run_id": run_id, "type": ar.type,
                "sha256": ar.sha256, "ref": ar.ref,
                "size_bytes": ar.size_bytes, "created_at": now,
            })
        if artifact_rows:
            await db.run_sync(lambda s: s.bulk_insert_mappings(Artifact, artifact_rows))

        # Schema drift detection and schema registry update
        evidence_level = 2
        if result.status == "success":
            dataset = run.dataset
            rows: Any = result.parsed_data
            policy = (getattr(dataset, "schema_policy", None) or "warn").lower() if dataset else "warn"

            # Only infer schema for list-of-dict parsed rows
            if (
                dataset
                and isinstance(rows, list)
                and rows
                and all(isinstance(r, dict) for r in rows)
            ):
                new_schema = infer_schema_from_rows(rows)
                new_schema_sha = schema_sha256(new_schema)

                existing_q = await db.execute(
                    select(DatasetSchema)
                    .where(DatasetSchema.dataset_id == dataset.id)
                    .order_by(DatasetSchema.version.desc())
                    .limit(1)
                )
                existing = existing_q.scalar_one_or_none()

                has_change = False
                is_breaking = False

                if existing is None:
                    # First schema version for this dataset
                    new_version = 1
                    has_change = True
                    diff_payload: dict[str, Any] | None = None
                elif existing.schema_sha256 != new_schema_sha:
                    # Schema changed, compute drift
                    old_schema = json.loads(existing.schema_json)
                    diff_payload = compute_schema_diff(old_schema, new_schema)
                    has_change = True
                    is_breaking = bool(diff_payload.get("has_breaking"))
                    new_version = existing.version + 1

                    # Persist schema_diff as an artifact for observability
                    diff_bytes = canonical_json(diff_payload).encode("utf-8")
                    diff_sha = sha256_bytes(diff_bytes)
                    cas.put(diff_bytes)
                    diff_artifact = Artifact(
                        id=artifact_id(),
                        run_id=run_id,
                        type="schema_diff",
                        sha256=diff_sha,
                        ref=diff_sha,
                        size_bytes=len(diff_bytes),
                        created_at=now,
                    )
                    db.add(diff_artifact)
                else:
                    # No schema change
                    new_version = None
                    diff_payload = None

                if has_change and new_version is not None:
                    schema_row = DatasetSchema(
                        id=schema_id(),
                        dataset_id=dataset.id,
                        version=new_version,
                        schema_json=canonical_json(new_schema),
                        schema_sha256=new_schema_sha,
                        created_at=now,
                    )
                    db.add(schema_row)

                # Apply schema policy for breaking changes
                if is_breaking:
                    if policy == "strict":
                        run.status = "failed"
                        run.error_code = "SCHEMA_DRIFT_BREAKING"
                        run.error_detail = "Breaking schema drift detected"
                    elif policy == "warn":
                        evidence_level = 1

        if result.status in ("success", "degraded", "cached") and run.status in ("success", "degraded", "cached"):
            from traceapi.core.toolchain import current_lock_sha256
            if result.status == "degraded":
                evidence_level = min(evidence_level, 1)
            if result.status == "cached":
                evidence_level = 1
            proof = Proof(
                id=result.proof_id,
                run_id=run_id,
                snapshot_id=result.snapshot_id,
                proof_sha256=result.proof_sha256,
                visibility="private",
                evidence_level=evidence_level,
                toolchain_lock_sha256=current_lock_sha256(),
                created_at=now,
            )
            db.add(proof)

        # ---- Alerting: diff / drift / failure + change summary + incident ----
        try:
            from traceapi.core.alerting import create_alert, fire_webhooks
            from traceapi.core.incident import check_and_escalate

            has_diff = any(a.type.startswith("diff_") for a in result.artifacts)
            has_schema_diff = any(a.type == "schema_diff" for a in result.artifacts)

            if has_diff and result.status == "success":
                # Build change summary from diff artifact
                change_detail = f"Run {run_id} detected data changes"
                try:
                    from traceapi.core.change_summary import build_change_summary
                    for ar in result.artifacts:
                        if ar.type.startswith("diff_"):
                            raw_diff = cas.get(ar.sha256)
                            if raw_diff:
                                diff_data = json.loads(raw_diff)
                                summary = build_change_summary(diff_data)
                                change_detail = summary.get("headline", change_detail)
                            break
                except Exception:
                    pass

                await create_alert(
                    db, dataset_id=run.dataset_id, run_id=run_id,
                    proof_id=result.proof_id, alert_type="change", severity="info",
                    title="Data change detected",
                    detail=change_detail,
                )
                await fire_webhooks(
                    db, dataset_id=run.dataset_id, event="change",
                    payload={"run_id": run_id, "proof_id": result.proof_id, "summary": change_detail},
                )

            if has_schema_diff:
                sev = "critical" if is_breaking else "warning"
                await create_alert(
                    db, dataset_id=run.dataset_id, run_id=run_id,
                    proof_id=result.proof_id if run.status == "success" else None,
                    alert_type="drift", severity=sev,
                    title="Schema drift detected" + (" (BREAKING)" if is_breaking else ""),
                    detail=f"Schema changed in run {run_id}",
                )
                await fire_webhooks(
                    db, dataset_id=run.dataset_id, event="drift",
                    payload={"run_id": run_id, "breaking": is_breaking},
                )
                await check_and_escalate(db, run.dataset_id, "drift", sev)

            if run.status == "failed":
                await create_alert(
                    db, dataset_id=run.dataset_id, run_id=run_id,
                    alert_type="failure", severity="critical",
                    title=f"Run failed: {run.error_code or 'unknown'}",
                    detail=run.error_detail,
                )
                await fire_webhooks(
                    db, dataset_id=run.dataset_id, event="failure",
                    payload={"run_id": run_id, "error_code": run.error_code},
                )
                await check_and_escalate(db, run.dataset_id, "failure", "critical")

        except Exception as alert_exc:
            logger.warning("Alerting error (non-fatal): %s", alert_exc)

        if result.status in ("success", "degraded"):
            try:
                fm = json.loads(result.snapshot_fetch_meta_json or "{}")
                if fm.get("etag") or fm.get("last_modified"):
                    from traceapi.core.fetch_cache import set_fetch_cache
                    await set_fetch_cache(
                        binding.source_id,
                        fm.get("etag"),
                        fm.get("last_modified"),
                    )
            except Exception:
                pass

        logger.info("Run %s completed: status=%s proof=%s retries=%d",
                     run_id, result.status, result.proof_id, run.retry_count)

        try:
            from traceapi.core.metrics import record_run
            start = run.started_at or now
            duration_sec = 0.0
            try:
                t0 = datetime.fromisoformat(start.replace("Z", "+00:00"))
                t1 = datetime.fromisoformat(now.replace("Z", "+00:00"))
                duration_sec = (t1 - t0).total_seconds()
            except Exception:
                pass
            record_run(run.status or "unknown", duration_sec)
        except Exception:
            pass


async def _persist_io_result(run_id: str, io_result: IOSegmentResult, source_id: str) -> None:
    """Persist snapshot and update run.snapshot_id (segmented pipeline IO phase)."""
    now = _now_iso()
    async with get_session() as db:
        run = await db.get(Run, run_id)
        if not run:
            return
        snap = Snapshot(
            id=io_result.snapshot_id,
            source_id=source_id,
            captured_at=now,
            raw_sha256=io_result.snapshot_raw_sha256,
            normalized_sha256=io_result.snapshot_normalized_sha256,
            raw_ref=io_result.raw_ref,
            headers_json=io_result.headers_json,
            fetch_meta_json=io_result.fetch_meta_json,
        )
        db.add(snap)
        run.snapshot_id = io_result.snapshot_id


def _cpu_dict_to_result(cpu_dict: dict) -> SimpleNamespace:
    """Build a result-like object for persist logic."""
    r = SimpleNamespace()
    r.status = cpu_dict.get("status", "success")
    r.parsed_data = cpu_dict.get("parsed_data")
    r.steps = cpu_dict.get("steps", [])
    r.artifacts = cpu_dict.get("artifacts", [])
    r.proof_id = cpu_dict.get("proof_id", "")
    r.proof_sha256 = cpu_dict.get("proof_sha256", "")
    r.snapshot_id = cpu_dict.get("snapshot_id", "")
    r.run_sha256 = cpu_dict.get("run_sha256", "")
    r.error_code = cpu_dict.get("error_code")
    r.error_detail = cpu_dict.get("error_detail")
    r.snapshot_raw_sha256 = cpu_dict.get("snapshot_raw_sha256", "")
    return r


async def _persist_cpu_result(
    run_id: str,
    cpu_dict: dict,
    cas: Any,
) -> None:
    """Persist steps, artifacts, schema, proof, run update (segmented pipeline CPU phase)."""
    result = _cpu_dict_to_result(cpu_dict)
    now = _now_iso()

    if result.status == "failed":
        await _mark_failed(run_id, result.error_code or "UNKNOWN", result.error_detail or "")
        return

    async with get_session() as db:
        run = await db.get(Run, run_id)
        if not run or not run.snapshot_id:
            return

        run.status = result.status
        run.finished_at = now
        run.error_code = result.error_code
        run.error_detail = result.error_detail
        run.run_sha256 = result.run_sha256
        run.lease_owner = None
        run.lease_expires_at = None

        if result.steps:
            step_rows = []
            for sr in result.steps:
                duration_ms = None
                if getattr(sr, "started_at", None) and getattr(sr, "finished_at", None):
                    try:
                        t0 = datetime.fromisoformat(sr.started_at)
                        t1 = datetime.fromisoformat(sr.finished_at)
                        duration_ms = int((t1 - t0).total_seconds() * 1000)
                    except Exception:
                        pass
                step_rows.append({
                    "run_id": run_id, "idx": sr.idx, "step_name": sr.step_name,
                    "input_sha256": getattr(sr, "input_sha256", None),
                    "output_sha256": getattr(sr, "output_sha256", None),
                    "logs_sha256": getattr(sr, "logs_sha256", None),
                    "status": getattr(sr, "status", "ok"),
                    "started_at": getattr(sr, "started_at", ""),
                    "finished_at": getattr(sr, "finished_at"),
                    "duration_ms": duration_ms, "bytes_processed": 0,
                })
            await db.run_sync(lambda s: s.bulk_insert_mappings(RunStep, step_rows))

        artifact_rows = []
        total_bytes = 0
        for ar in result.artifacts:
            if total_bytes + ar.size_bytes > settings.run_max_bytes:
                break
            if len(artifact_rows) >= settings.run_max_artifacts:
                break
            total_bytes += ar.size_bytes
            artifact_rows.append({
                "id": ar.id, "run_id": run_id, "type": ar.type,
                "sha256": ar.sha256, "ref": ar.ref,
                "size_bytes": ar.size_bytes, "created_at": now,
            })
        if artifact_rows:
            await db.run_sync(lambda s: s.bulk_insert_mappings(Artifact, artifact_rows))

        evidence_level = 2
        has_schema_diff_seg = False
        if result.status == "success":
            dataset = run.dataset
            rows: Any = result.parsed_data
            policy = (getattr(dataset, "schema_policy", None) or "warn").lower() if dataset else "warn"

            if (
                dataset
                and isinstance(rows, list)
                and rows
                and all(isinstance(r, dict) for r in rows)
            ):
                new_schema = infer_schema_from_rows(rows)
                new_schema_sha = schema_sha256(new_schema)
                existing_q = await db.execute(
                    select(DatasetSchema)
                    .where(DatasetSchema.dataset_id == dataset.id)
                    .order_by(DatasetSchema.version.desc())
                    .limit(1)
                )
                existing = existing_q.scalar_one_or_none()
                has_change = False
                is_breaking = False
                if existing is None:
                    new_version = 1
                    has_change = True
                    diff_payload = None
                elif existing.schema_sha256 != new_schema_sha:
                    old_schema = json.loads(existing.schema_json)
                    diff_payload = compute_schema_diff(old_schema, new_schema)
                    has_change = True
                    has_schema_diff_seg = True
                    is_breaking = bool(diff_payload.get("has_breaking"))
                    new_version = existing.version + 1
                    diff_bytes = canonical_json(diff_payload).encode("utf-8")
                    diff_sha = sha256_bytes(diff_bytes)
                    cas.put(diff_bytes)
                    diff_artifact = Artifact(
                        id=artifact_id(), run_id=run_id, type="schema_diff",
                        sha256=diff_sha, ref=diff_sha, size_bytes=len(diff_bytes),
                        created_at=now,
                    )
                    db.add(diff_artifact)
                else:
                    new_version = None
                    diff_payload = None

                if has_change and new_version is not None:
                    schema_row = DatasetSchema(
                        id=schema_id(), dataset_id=dataset.id, version=new_version,
                        schema_json=canonical_json(new_schema), schema_sha256=new_schema_sha,
                        created_at=now,
                    )
                    db.add(schema_row)

                if is_breaking:
                    if policy == "strict":
                        run.status = "failed"
                        run.error_code = "SCHEMA_DRIFT_BREAKING"
                        run.error_detail = "Breaking schema drift detected"
                    elif policy == "warn":
                        evidence_level = 1

        if result.status in ("success", "degraded") and run.status in ("success", "degraded"):
            from traceapi.core.toolchain import current_lock_sha256
            if result.status == "degraded":
                evidence_level = min(evidence_level, 1)
            proof = Proof(
                id=result.proof_id, run_id=run_id, snapshot_id=result.snapshot_id,
                proof_sha256=result.proof_sha256, visibility="private", evidence_level=evidence_level,
                toolchain_lock_sha256=current_lock_sha256(), created_at=now,
            )
            db.add(proof)

        try:
            from traceapi.core.alerting import create_alert, fire_webhooks
            from traceapi.core.incident import check_and_escalate

            has_diff = any(a.type.startswith("diff_") for a in result.artifacts)

            if has_diff and result.status == "success":
                change_detail = f"Run {run_id} detected data changes"
                try:
                    from traceapi.core.change_summary import build_change_summary
                    for ar in result.artifacts:
                        if ar.type.startswith("diff_"):
                            raw_diff = cas.get(ar.sha256)
                            if raw_diff:
                                diff_data = json.loads(raw_diff)
                                summary = build_change_summary(diff_data)
                                change_detail = summary.get("headline", change_detail)
                            break
                except Exception:
                    pass
                await create_alert(
                    db, dataset_id=run.dataset_id, run_id=run_id,
                    proof_id=result.proof_id, alert_type="change", severity="info",
                    title="Data change detected", detail=change_detail,
                )
                await fire_webhooks(
                    db, dataset_id=run.dataset_id, event="change",
                    payload={"run_id": run_id, "proof_id": result.proof_id, "summary": change_detail},
                )

            if has_schema_diff_seg:
                sev = "critical" if run.status == "failed" else "warning"
                await create_alert(
                    db, dataset_id=run.dataset_id, run_id=run_id,
                    proof_id=result.proof_id if run.status == "success" else None,
                    alert_type="drift", severity=sev,
                    title="Schema drift detected",
                    detail=f"Schema changed in run {run_id}",
                )
                await fire_webhooks(
                    db, dataset_id=run.dataset_id, event="drift",
                    payload={"run_id": run_id, "breaking": run.status == "failed"},
                )
                await check_and_escalate(db, run.dataset_id, "drift", sev)

            if run.status == "failed":
                await create_alert(
                    db, dataset_id=run.dataset_id, run_id=run_id,
                    alert_type="failure", severity="critical",
                    title=f"Run failed: {run.error_code or 'unknown'}",
                    detail=run.error_detail or "",
                )
                await fire_webhooks(
                    db, dataset_id=run.dataset_id, event="failure",
                    payload={"run_id": run_id, "error_code": run.error_code},
                )
                await check_and_escalate(db, run.dataset_id, "failure", "critical")

        except Exception as alert_exc:
            logger.warning("Alerting error (non-fatal): %s", alert_exc)

        try:
            from traceapi.core.metrics import record_run
            start = run.started_at or now
            duration_sec = 0.0
            try:
                t0 = datetime.fromisoformat(start.replace("Z", "+00:00"))
                t1 = datetime.fromisoformat(now.replace("Z", "+00:00"))
                duration_sec = (t1 - t0).total_seconds()
            except Exception:
                pass
            record_run(run.status or "unknown", duration_sec)
        except Exception:
            pass

        logger.info("Run %s CPU segment done: status=%s", run_id, run.status)


async def _process_run_io_segment(run_id: str, cpu_queue: asyncio.Queue) -> None:
    """Execute IO segment (fetch+snapshot) and enqueue for CPU worker."""
    from traceapi.core.cas_backend import create_cas
    cas = create_cas(immutable=settings.storage_immutable)

    async with get_session() as db:
        run = await db.get(Run, run_id)
        if not run or run.status != "leased":
            return

        run.status = "running"
        await db.flush()

        binding_result = await db.execute(
            select(DatasetBinding).where(DatasetBinding.dataset_id == run.dataset_id)
        )
        binding = binding_result.scalar_one_or_none()
        if not binding:
            await _mark_failed(run_id, "NO_BINDING", "Dataset has no source/pipeline binding")
            return

        source = await db.get(Source, binding.source_id)
        if not source:
            await _mark_failed(run_id, "NO_SOURCE", "Source not found")
            return

        pl_result = await db.execute(
            select(Pipeline).where(
                Pipeline.id == run.pipeline_id, Pipeline.version == run.pipeline_version
            )
        )
        pl = pl_result.scalar_one_or_none()
        if not pl:
            await _mark_failed(run_id, "NO_PIPELINE", "Pipeline version not found")
            return

        source_config = json.loads(source.config_json)
        source_url = source_config.get("url", "")
        if not source_url:
            await _mark_failed(run_id, "NO_URL", "Source config has no 'url' field")
            return

        spec = parse_pipeline_spec(pl.spec_json)

    try:
        io_result = await asyncio.wait_for(
            execute_pipeline_io_segment(source_url, spec, cas, source_id=binding.source_id),
            timeout=settings.run_max_duration_ms / 1000,
        )
    except asyncio.TimeoutError:
        await _mark_failed(run_id, "RUN_TIMEOUT", f"Pipeline IO exceeded {settings.run_max_duration_ms}ms")
        return
    except TraceAPIError as exc:
        await _mark_failed(run_id, exc.code, exc.detail)
        return
    except Exception as exc:
        error_code = type(exc).__name__
        if "timeout" in str(exc).lower():
            error_code = "FETCH_TIMEOUT"
        elif "SSRF" in type(exc).__name__:
            error_code = "FETCH_BLOCKED"
        await _mark_failed(run_id, error_code, str(exc))
        logger.error("Run %s IO segment failed: %s", run_id, exc, exc_info=True)
        return

    await _persist_io_result(run_id, io_result, binding.source_id)

    cpu_input = CPUSegmentInput(
        content_sha256=io_result.content_sha256,
        snapshot_id=io_result.snapshot_id,
        snapshot_raw_sha256=io_result.snapshot_raw_sha256,
        snapshot_normalized_sha256=io_result.snapshot_normalized_sha256,
        raw_ref=io_result.raw_ref,
        headers_json=io_result.headers_json,
        fetch_meta_json=io_result.fetch_meta_json,
    )
    await cpu_queue.put((run_id, cpu_input))


async def _process_run_cpu_segment(
    run_id: str,
    cpu_input: CPUSegmentInput,
) -> None:
    """Execute CPU segment (parse+diff) and persist results."""
    from traceapi.core.cas_backend import create_cas
    cas = create_cas(immutable=settings.storage_immutable)

    async with get_session() as db:
        run = await db.get(Run, run_id)
        if not run or not run.snapshot_id:
            logger.warning("Run %s missing snapshot, skipping CPU segment", run_id)
            return

        binding_result = await db.execute(
            select(DatasetBinding).where(DatasetBinding.dataset_id == run.dataset_id)
        )
        binding = binding_result.scalar_one_or_none()
        if not binding:
            return

        pl_result = await db.execute(
            select(Pipeline).where(
                Pipeline.id == run.pipeline_id, Pipeline.version == run.pipeline_version
            )
        )
        pl = pl_result.scalar_one_or_none()
        if not pl:
            return

        spec = parse_pipeline_spec(pl.spec_json)

        prev_run_result = await db.execute(
            select(Run)
            .where(Run.dataset_id == run.dataset_id, Run.status == "success", Run.id != run_id)
            .order_by(Run.started_at.desc())
            .limit(1)
        )
        prev_run = prev_run_result.scalar_one_or_none()
        previous_output = None
        previous_row_key = None
        if prev_run:
            prev_art_result = await db.execute(
                select(Artifact).where(Artifact.run_id == prev_run.id, Artifact.type == "json").limit(1)
            )
            prev_art = prev_art_result.scalar_one_or_none()
            if prev_art:
                raw = cas.get(prev_art.sha256)
                if raw:
                    previous_output = json.loads(raw)
            from traceapi.engine.pipeline_spec import ParseStep
            for s in spec.steps:
                if isinstance(s, ParseStep) and s.row_key:
                    previous_row_key = s.row_key
                    break

        ds_obj = await db.get(Dataset, run.dataset_id)
        ds_ignore_rules = None
        if ds_obj and ds_obj.ignore_rules:
            try:
                ds_ignore_rules = json.loads(ds_obj.ignore_rules)
            except Exception:
                pass

    cpu_dict = await asyncio.to_thread(
        execute_pipeline_cpu_segment,
        cpu_input, spec, cas,
        previous_output=previous_output,
        previous_row_key=previous_row_key,
        ignore_rules=ds_ignore_rules,
    )

    await _persist_cpu_result(run_id, cpu_dict, cas)


async def _io_worker_loop(cpu_queue: asyncio.Queue) -> None:
    """IO worker: lease runs, execute IO segment, enqueue for CPU."""
    global _worker_id
    while True:
        try:
            await _reclaim_expired_leases()

            async with get_session() as db:
                result = await db.execute(
                    select(Run)
                    .where(Run.status == "queued")
                    .order_by(Run.priority.desc(), Run.started_at)
                    .limit(settings.pipeline_io_concurrency)
                )
                candidates = [r.id for r in result.scalars().all()]

            leased = []
            for rid in candidates:
                if await _try_lease_run(rid, _worker_id):
                    leased.append(rid)

            if leased:
                logger.info("IO workers leased %d run(s): %s", len(leased), leased)
                tasks = [_process_run_io_segment(rid, cpu_queue) for rid in leased]
                await asyncio.gather(*tasks, return_exceptions=True)
            else:
                await asyncio.sleep(settings.worker_poll_interval)
        except Exception:
            logger.error("IO worker loop error", exc_info=True)
            await asyncio.sleep(settings.worker_poll_interval * 2)


async def _cpu_worker_loop(cpu_queue: asyncio.Queue) -> None:
    """CPU worker: dequeue, execute CPU segment, persist."""
    while True:
        try:
            try:
                item = await asyncio.wait_for(
                    cpu_queue.get(),
                    timeout=settings.worker_poll_interval * 2,
                )
            except asyncio.TimeoutError:
                continue

            run_id, cpu_input = item
            await _process_run_cpu_segment(run_id, cpu_input)
        except Exception:
            logger.error("CPU worker loop error", exc_info=True)
            await asyncio.sleep(1)


async def _reclaim_expired_leases() -> list[str]:
    """Find runs with expired leases and reset them to queued."""
    now = _now_iso()
    reclaimed = []
    async with get_session() as db:
        result = await db.execute(
            select(Run).where(
                Run.status == "leased",
                Run.lease_expires_at < now,
            )
        )
        for run in result.scalars().all():
            if run.retry_count < run.max_retries:
                run.status = "queued"
                run.lease_owner = None
                run.lease_expires_at = None
                run.retry_count += 1
                reclaimed.append(run.id)
                logger.warning("Reclaimed expired lease on run %s", run.id)
            else:
                run.status = "failed"
                run.error_code = "LEASE_EXPIRED"
                run.error_detail = "Worker lease expired and max retries reached"
                run.finished_at = now
                run.lease_owner = None
    return reclaimed


async def worker_loop() -> None:
    """Main worker loop — lease-based with retry and backpressure."""
    global _worker_id
    await init_db()
    _worker_id = settings.get_worker_id()
    logger.info("Worker %s started, poll=%.1fs, lease=%ds, concurrency=%d",
                _worker_id, settings.worker_poll_interval,
                settings.worker_lease_duration_s, settings.worker_concurrency)

    # Configure egress policy at startup
    from traceapi.core.ssrf import configure_domain_policy
    configure_domain_policy(
        allowlist=settings.get_domain_allowlist(),
        denylist=settings.get_domain_denylist(),
    )

    # Pre-warm Playwright pool when enabled (avoid cold start on first fetch)
    if getattr(settings, "playwright_pool_size", 0) > 0:
        try:
            from traceapi.engine.playwright_pool import get_pool
            pool = get_pool()
            if pool:
                browser = await pool.acquire(timeout_ms=15_000)
                pool.release(browser)
                logger.info("Playwright pool pre-warmed (%d instances)", settings.playwright_pool_size)
        except Exception as e:
            logger.debug("Playwright pool pre-warm skipped: %s", e)

    if settings.use_segmented_pipeline:
        cpu_queue: asyncio.Queue = asyncio.Queue(
            maxsize=settings.pipeline_io_concurrency * 4,
        )
        io_tasks = [
            asyncio.create_task(_io_worker_loop(cpu_queue))
            for _ in range(settings.pipeline_io_concurrency)
        ]
        cpu_tasks = [
            asyncio.create_task(_cpu_worker_loop(cpu_queue))
            for _ in range(settings.pipeline_cpu_concurrency)
        ]
        logger.info("Segmented pipeline: %d IO + %d CPU workers",
                    settings.pipeline_io_concurrency, settings.pipeline_cpu_concurrency)
        await asyncio.gather(*io_tasks, *cpu_tasks)
        return

    while True:
        try:
            # Reclaim expired leases
            await _reclaim_expired_leases()

            # Find queued runs
            async with get_session() as db:
                result = await db.execute(
                    select(Run)
                    .where(Run.status == "queued")
                    .order_by(Run.priority.desc(), Run.started_at)
                    .limit(settings.worker_concurrency)
                )
                candidates = [r.id for r in result.scalars().all()]

            if candidates:
                leased = []
                for rid in candidates:
                    if await _try_lease_run(rid, _worker_id):
                        leased.append(rid)

                if leased:
                    logger.info("Leased %d run(s): %s", len(leased), leased)
                    tasks = [_process_run(rid) for rid in leased]
                    await asyncio.gather(*tasks, return_exceptions=True)
                else:
                    await asyncio.sleep(settings.worker_poll_interval)
            else:
                await asyncio.sleep(settings.worker_poll_interval)

        except Exception:
            logger.error("Worker loop error", exc_info=True)
            await asyncio.sleep(settings.worker_poll_interval * 2)
