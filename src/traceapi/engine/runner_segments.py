"""Pipeline segments for io/cpu parallelism. Segment A: fetch+snapshot. Segment B: parse+diff."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

from traceapi.core.cas import CAS
from traceapi.core.hashing import sha256_bytes
from traceapi.core.ids import snapshot_id
from traceapi.engine.pipeline_spec import FetchStep, PipelineSpec, SnapshotStep
from traceapi.engine.steps.fetch_http import FetchResult, execute_fetch_http
from traceapi.engine.steps.snapshot import SnapshotResult, execute_snapshot

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


@dataclass
class IOSegmentResult:
    """Output of fetch+snapshot segment."""
    snapshot_id: str
    snapshot_raw_sha256: str
    snapshot_normalized_sha256: str | None
    raw_ref: str
    headers_json: str
    fetch_meta_json: str
    content_sha256: str  # raw or normalized, for loading in CPU segment
    source_id: str = ""


async def execute_pipeline_io_segment(
    source_url: str,
    spec: PipelineSpec,
    cas: CAS,
    source_id: str = "",
) -> IOSegmentResult:
    """Execute fetch + snapshot only. IO-bound segment."""
    io_steps = [s for s in spec.steps if isinstance(s, (FetchStep, SnapshotStep))]
    raw_bytes = b""
    content_bytes = b""
    snap_id = ""
    raw_sha256 = ""
    raw_ref = ""
    headers_json = "{}"
    fetch_meta_json = "{}"
    normalized_sha256: str | None = None

    for step in io_steps:
        if isinstance(step, FetchStep):
            if step.engine == "playwright":
                from traceapi.engine.steps.fetch_playwright import execute_fetch_playwright
                fetch_result = await execute_fetch_playwright(source_url, step, cas)
            else:
                fetch_result = await execute_fetch_http(source_url, step, cas)
            raw_bytes = fetch_result.raw_bytes
            content_bytes = raw_bytes
            snap_id = snapshot_id()
            raw_sha256 = fetch_result.raw_sha256
            raw_ref = fetch_result.raw_ref
            headers_json = json.dumps(fetch_result.headers)
            fetch_meta_json = json.dumps(fetch_result.fetch_meta)
        elif isinstance(step, SnapshotStep):
            snap_result = execute_snapshot(raw_bytes, step, cas)
            if snap_result.normalized_sha256:
                normalized_sha256 = snap_result.normalized_sha256
                content_bytes = snap_result.normalized_bytes
            else:
                normalized_sha256 = raw_sha256

    content_sha256 = normalized_sha256 or raw_sha256
    return IOSegmentResult(
        snapshot_id=snap_id,
        snapshot_raw_sha256=raw_sha256,
        snapshot_normalized_sha256=normalized_sha256,
        raw_ref=raw_ref,
        headers_json=headers_json,
        fetch_meta_json=fetch_meta_json,
        content_sha256=content_sha256,
        source_id=source_id,
    )


@dataclass
class CPUSegmentInput:
    content_sha256: str
    snapshot_id: str
    snapshot_raw_sha256: str
    snapshot_normalized_sha256: str | None
    raw_ref: str
    headers_json: str
    fetch_meta_json: str


def execute_pipeline_cpu_segment(
    io_result: CPUSegmentInput,
    spec: PipelineSpec,
    cas: CAS,
    previous_output: Any | None = None,
    previous_row_key: list[str] | None = None,
    ignore_rules: dict | None = None,
) -> dict:
    """Execute parse through diff. CPU/mem-bound. Returns dict for RunResult construction."""
    from traceapi.engine.runner import RunResult, StepRecord, ArtifactRecord
    from traceapi.engine.steps.parse_json import execute_parse_json
    from traceapi.engine.steps.parse_html_table import execute_parse_html_table
    from traceapi.engine.steps.output_json_csv import OutputArtifact, execute_output
    from traceapi.engine.steps.diff_json import execute_diff_json
    from traceapi.engine.steps.diff_table import execute_diff_table
    from traceapi.core.hashing import canonical_json, sha256_bytes, compute_run_sha256, compute_proof_sha256
    from traceapi.core.ids import artifact_id, proof_id
    from traceapi.config import settings

    content_bytes = cas.get(io_result.content_sha256)
    if not content_bytes:
        return {"status": "failed", "error_code": "CAS_MISSING", "error_detail": "Content not found in CAS"}

    cpu_steps = [s for s in spec.steps if not isinstance(s, (FetchStep, SnapshotStep))]
    parsed_rows: list[dict] = []
    row_key: list[str] = []
    output_artifacts: list[OutputArtifact] = []
    artifact_records: list[ArtifactRecord] = []
    step_output_hashes = [io_result.snapshot_raw_sha256]
    if io_result.snapshot_normalized_sha256:
        step_output_hashes.append(io_result.snapshot_normalized_sha256)
    result_status = "success"
    final_output_sha256 = ""

    for step in cpu_steps:
        from traceapi.engine.pipeline_spec import ParseStep, TransformStep, OutputStep, DiffStep
        if isinstance(step, ParseStep):
            row_key = step.row_key or []
            parse_ok = False
            try:
                if step.format == "html_table":
                    parsed_rows = execute_parse_html_table(content_bytes, step.selector, step.row_key)
                elif step.format == "json":
                    parsed_rows = execute_parse_json(content_bytes, step.jsonpath)
                elif step.format == "raw":
                    parsed_rows = [{"raw": content_bytes.decode("utf-8", errors="replace")}]
                else:
                    parsed_rows = execute_parse_json(content_bytes, step.jsonpath)
                if parsed_rows:
                    parse_ok = True
            except Exception:
                pass
            if not parse_ok:
                from traceapi.core.self_heal import attempt_parse_recovery
                recovery = attempt_parse_recovery(
                    content_bytes, step.format, step.selector, step.jsonpath
                )
                if recovery and recovery.get("rows"):
                    parsed_rows = recovery["rows"]
                    result_status = "degraded"
            if isinstance(parsed_rows, list) and len(parsed_rows) > settings.parse_max_rows:
                parsed_rows = parsed_rows[: settings.parse_max_rows]
                result_status = "degraded"
            h = sha256_bytes(canonical_json(parsed_rows).encode())
            step_output_hashes.append(h)
        elif isinstance(step, OutputStep):
            output_artifacts = execute_output(parsed_rows, step.formats, cas)
            for a in output_artifacts:
                artifact_records.append(ArtifactRecord(
                    id=artifact_id(), type=a.format, sha256=a.sha256, ref=a.sha256, size_bytes=a.size_bytes,
                ))
            final_output_sha256 = output_artifacts[0].sha256 if output_artifacts else ""
            step_output_hashes.append(final_output_sha256)
        elif isinstance(step, DiffStep) and getattr(step, "enabled", True) and previous_output is not None:
            from traceapi.core.noise_filter import IgnoreRules, filter_rows_for_diff, is_significant
            rules = IgnoreRules.from_dict(ignore_rules)
            filtered_old = filter_rows_for_diff(previous_output, rules) if isinstance(previous_output, list) else previous_output
            filtered_new = filter_rows_for_diff(parsed_rows, rules) if isinstance(parsed_rows, list) else parsed_rows
            effective_key = row_key or previous_row_key or []
            if step.mode == "table" and effective_key:
                diff_result = execute_diff_table(filtered_old, filtered_new, effective_key, cas)
            else:
                diff_result = execute_diff_json(filtered_old, filtered_new, cas)
            step_output_hashes.append(diff_result.diff_sha256)
            total_rows = len(parsed_rows) if isinstance(parsed_rows, list) else 1
            if is_significant(diff_result.diff_data, rules, total_rows):
                artifact_records.append(ArtifactRecord(
                    id=artifact_id(), type=f"diff_{step.mode}",
                    sha256=diff_result.diff_sha256, ref=diff_result.diff_sha256,
                    size_bytes=len(diff_result.diff_bytes),
                ))

    spec_sha256 = spec.compute_sha256()
    if not final_output_sha256 and parsed_rows:
        final_output_sha256 = sha256_bytes(canonical_json(parsed_rows).encode())
    artifact_sha256s = [a.sha256 for a in artifact_records]
    run_sha256 = compute_run_sha256(
        snapshot_raw_sha256=io_result.snapshot_raw_sha256,
        spec_sha256=spec_sha256,
        step_output_hashes=step_output_hashes,
        final_output_sha256=final_output_sha256,
        artifact_sha256s=artifact_sha256s,
    )
    proof_id_val = proof_id()
    proof_sha256 = compute_proof_sha256(
        run_sha256=run_sha256,
        snapshot_raw_sha256=io_result.snapshot_raw_sha256,
        spec_sha256=spec_sha256,
        artifact_sha256s=artifact_sha256s,
    )

    return {
        "status": result_status,
        "parsed_data": parsed_rows,
        "artifacts": artifact_records,
        "run_sha256": run_sha256,
        "proof_id": proof_id_val,
        "proof_sha256": proof_sha256,
        "snapshot_id": io_result.snapshot_id,
        "snapshot_raw_sha256": io_result.snapshot_raw_sha256,
        "snapshot_normalized_sha256": io_result.snapshot_normalized_sha256,
        "snapshot_raw_ref": io_result.raw_ref,
        "headers_json": io_result.headers_json,
        "fetch_meta_json": io_result.fetch_meta_json,
    }
