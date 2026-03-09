"""Replay — re-execute a pipeline from a stored snapshot (no re-fetch)."""

from __future__ import annotations

import json
from typing import Any

from traceapi.core.cas import CAS
from traceapi.core.hashing import canonical_json, compute_proof_sha256, compute_run_sha256, sha256_bytes
from traceapi.core.ids import artifact_id, proof_id
from traceapi.engine.pipeline_spec import (
    DiffStep,
    FetchStep,
    OutputStep,
    ParseStep,
    PipelineSpec,
    SnapshotStep,
    TransformStep,
)
from traceapi.engine.runner import ArtifactRecord, RunResult, StepRecord, _now_iso
from traceapi.engine.steps.diff_json import execute_diff_json
from traceapi.engine.steps.diff_table import execute_diff_table
from traceapi.engine.steps.output_json_csv import execute_output
from traceapi.engine.steps.parse_html_table import execute_parse_html_table
from traceapi.engine.steps.parse_json import execute_parse_json
from traceapi.engine.steps.snapshot import execute_snapshot


async def replay_from_snapshot(
    snapshot_raw_sha256: str,
    snapshot_id_val: str,
    spec: PipelineSpec,
    cas: CAS,
    previous_output: Any | None = None,
    previous_row_key: list[str] | None = None,
) -> RunResult:
    """Re-run the pipeline using an already-stored snapshot (no network fetch)."""
    raw_bytes = cas.get(snapshot_raw_sha256)
    if raw_bytes is None:
        raise ValueError(f"Snapshot {snapshot_raw_sha256} not found in CAS")

    result = RunResult(
        snapshot_id=snapshot_id_val,
        snapshot_raw_sha256=snapshot_raw_sha256,
        snapshot_normalized_sha256=None,
        snapshot_raw_ref=snapshot_raw_sha256,
        snapshot_headers_json="{}",
        snapshot_fetch_meta_json=json.dumps({"engine": "replay", "source": "cas"}),
    )

    step_output_hashes: list[str] = []
    content_bytes = raw_bytes
    parsed_rows: list[dict[str, Any]] = []
    artifact_sha256s: list[str] = []
    final_output_sha256 = ""
    spec_sha256 = spec.compute_sha256()
    row_key: list[str] = []

    for idx, step in enumerate(spec.steps):
        step_name = step.type
        rec = StepRecord(idx=idx, step_name=step_name, started_at=_now_iso())

        if isinstance(step, FetchStep):
            rec.output_sha256 = snapshot_raw_sha256
            step_output_hashes.append(snapshot_raw_sha256)
            rec.status = "skipped"  # no re-fetch in replay

        elif isinstance(step, SnapshotStep):
            snap = execute_snapshot(raw_bytes, step, cas)
            if snap.normalized_sha256:
                result.snapshot_normalized_sha256 = snap.normalized_sha256
                content_bytes = snap.normalized_bytes
                rec.output_sha256 = snap.normalized_sha256
                step_output_hashes.append(snap.normalized_sha256)
            else:
                rec.output_sha256 = snapshot_raw_sha256
                step_output_hashes.append(snapshot_raw_sha256)

        elif isinstance(step, ParseStep):
            row_key = step.row_key or []
            if step.format == "html_table":
                parsed_rows = execute_parse_html_table(content_bytes, step.selector, step.row_key)
            elif step.format == "json":
                parsed_rows = execute_parse_json(content_bytes, step.jsonpath)
            else:
                parsed_rows = execute_parse_json(content_bytes, step.jsonpath)
            h = sha256_bytes(canonical_json(parsed_rows).encode())
            rec.output_sha256 = h
            step_output_hashes.append(h)

        elif isinstance(step, TransformStep):
            h = sha256_bytes(canonical_json(parsed_rows).encode())
            rec.output_sha256 = h
            step_output_hashes.append(h)

        elif isinstance(step, OutputStep):
            arts = execute_output(parsed_rows, step.formats, cas)
            for a in arts:
                ar = ArtifactRecord(id=artifact_id(), type=a.format, sha256=a.sha256, ref=a.sha256, size_bytes=a.size_bytes)
                result.artifacts.append(ar)
                artifact_sha256s.append(a.sha256)
            if arts:
                final_output_sha256 = arts[0].sha256
                rec.output_sha256 = final_output_sha256
            step_output_hashes.append(final_output_sha256)

        elif isinstance(step, DiffStep):
            if step.enabled and previous_output is not None:
                ek = row_key or previous_row_key or []
                if step.mode == "table" and ek:
                    dr = execute_diff_table(previous_output, parsed_rows, ek, cas)
                else:
                    dr = execute_diff_json(previous_output, parsed_rows, cas)
                da = ArtifactRecord(id=artifact_id(), type=f"diff_{step.mode}", sha256=dr.diff_sha256, ref=dr.diff_sha256, size_bytes=len(dr.diff_bytes))
                result.artifacts.append(da)
                artifact_sha256s.append(dr.diff_sha256)
                rec.output_sha256 = dr.diff_sha256
                step_output_hashes.append(dr.diff_sha256)
            else:
                rec.status = "skipped"

        rec.finished_at = _now_iso()
        result.steps.append(rec)

    result.parsed_data = parsed_rows
    if not final_output_sha256 and parsed_rows:
        final_output_sha256 = sha256_bytes(canonical_json(parsed_rows).encode())

    result.run_sha256 = compute_run_sha256(
        snapshot_raw_sha256=snapshot_raw_sha256,
        spec_sha256=spec_sha256,
        step_output_hashes=step_output_hashes,
        final_output_sha256=final_output_sha256,
        artifact_sha256s=artifact_sha256s,
    )
    result.proof_id = proof_id()
    result.proof_sha256 = compute_proof_sha256(
        run_sha256=result.run_sha256,
        snapshot_raw_sha256=snapshot_raw_sha256,
        spec_sha256=spec_sha256,
        artifact_sha256s=artifact_sha256s,
    )

    return result
