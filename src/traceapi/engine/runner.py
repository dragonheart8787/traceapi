"""Pipeline runner — orchestrates all steps for a single run, producing the full evidence chain."""

from __future__ import annotations

import json
import logging
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from traceapi.core.cas import CAS
from traceapi.core.hashing import (
    canonical_json,
    compute_proof_sha256,
    compute_run_sha256,
    sha256_bytes,
)
from traceapi.core.ids import artifact_id, proof_id, snapshot_id
from traceapi.engine.pipeline_spec import (
    DiffStep,
    FetchStep,
    OutputStep,
    ParseStep,
    PipelineSpec,
    SnapshotStep,
    TransformStep,
)
from traceapi.engine.steps.diff_json import execute_diff_json
from traceapi.engine.steps.diff_table import execute_diff_table
from traceapi.engine.steps.fetch_http import FetchResult, execute_fetch_http
from traceapi.engine.steps.output_json_csv import OutputArtifact, execute_output
from traceapi.engine.steps.parse_html_table import execute_parse_html_table
from traceapi.engine.steps.parse_json import execute_parse_json
from traceapi.engine.steps.snapshot import SnapshotResult, execute_snapshot

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class StepRecord:
    idx: int
    step_name: str
    input_sha256: str | None = None
    output_sha256: str | None = None
    logs_sha256: str | None = None
    status: str = "ok"
    started_at: str = ""
    finished_at: str | None = None


@dataclass
class ArtifactRecord:
    id: str
    type: str
    sha256: str
    ref: str
    size_bytes: int


@dataclass
class RunResult:
    """Complete result of a pipeline run."""

    snapshot_id: str
    snapshot_raw_sha256: str
    snapshot_normalized_sha256: str | None
    snapshot_raw_ref: str
    snapshot_headers_json: str
    snapshot_fetch_meta_json: str
    steps: list[StepRecord] = field(default_factory=list)
    artifacts: list[ArtifactRecord] = field(default_factory=list)
    parsed_data: Any = None
    run_sha256: str = ""
    proof_id: str = ""
    proof_sha256: str = ""
    error_code: str | None = None
    error_detail: str | None = None
    status: str = "success"


async def execute_pipeline(
    source_url: str,
    spec: PipelineSpec,
    cas: CAS,
    previous_output: Any | None = None,
    previous_row_key: list[str] | None = None,
    ignore_rules: dict | None = None,
    *,
    source_id: str | None = None,
    fetch_cache_hint: dict | None = None,
    previous_run_info: dict | None = None,
) -> RunResult:
    """Execute all pipeline steps sequentially, building the hash chain."""
    result = RunResult(
        snapshot_id="",
        snapshot_raw_sha256="",
        snapshot_normalized_sha256=None,
        snapshot_raw_ref="",
        snapshot_headers_json="{}",
        snapshot_fetch_meta_json="{}",
    )

    step_output_hashes: list[str] = []
    raw_bytes: bytes = b""
    content_bytes: bytes = b""
    parsed_rows: list[dict[str, Any]] = []
    output_artifacts: list[OutputArtifact] = []
    artifact_sha256s: list[str] = []
    final_output_sha256 = ""
    spec_sha256 = spec.compute_sha256()
    row_key: list[str] = []

    try:
        for idx, step in enumerate(spec.steps):
            step_name = step.type
            step_record = StepRecord(idx=idx, step_name=step_name, started_at=_now_iso())

            if isinstance(step, FetchStep):
                step_record.input_sha256 = sha256_bytes(source_url.encode())
                if step.engine == "playwright":
                    from traceapi.engine.steps.fetch_playwright import execute_fetch_playwright
                    fetch_result = await execute_fetch_playwright(source_url, step, cas)
                else:
                    hint = fetch_cache_hint or {}
                    fetch_result = await execute_fetch_http(
                        source_url, step, cas,
                        source_id=source_id,
                        last_etag=hint.get("etag"),
                        last_modified=hint.get("last_modified"),
                    )

                if getattr(fetch_result, "cached", False) and previous_run_info:
                    result.status = "cached"
                    result.snapshot_id = previous_run_info.get("snapshot_id", "")
                    result.snapshot_raw_sha256 = previous_run_info.get("raw_sha256", "")
                    result.snapshot_normalized_sha256 = previous_run_info.get("normalized_sha256")
                    result.snapshot_raw_ref = previous_run_info.get("raw_ref", "")
                    result.snapshot_headers_json = previous_run_info.get("headers_json", "{}")
                    result.snapshot_fetch_meta_json = json.dumps(
                        {"engine": "http", "status_code": 304, "cached": True}
                    )
                    result.run_sha256 = sha256_bytes(
                        f"cached:{result.snapshot_id}:{result.snapshot_raw_sha256}".encode()
                    )
                    result.proof_id = proof_id()
                    result.proof_sha256 = sha256_bytes(
                        f"cached_proof:{result.proof_id}:{result.snapshot_raw_sha256}".encode()
                    )
                    break

                raw_bytes = fetch_result.raw_bytes
                content_bytes = raw_bytes
                result.snapshot_id = snapshot_id()
                result.snapshot_raw_sha256 = fetch_result.raw_sha256
                result.snapshot_raw_ref = fetch_result.raw_ref
                result.snapshot_headers_json = json.dumps(fetch_result.headers)
                result.snapshot_fetch_meta_json = json.dumps(fetch_result.fetch_meta)
                step_record.output_sha256 = fetch_result.raw_sha256
                step_output_hashes.append(fetch_result.raw_sha256)

            elif isinstance(step, SnapshotStep):
                step_record.input_sha256 = result.snapshot_raw_sha256
                snap_result = execute_snapshot(raw_bytes, step, cas)
                if snap_result.normalized_sha256:
                    result.snapshot_normalized_sha256 = snap_result.normalized_sha256
                    content_bytes = snap_result.normalized_bytes
                    step_record.output_sha256 = snap_result.normalized_sha256
                    step_output_hashes.append(snap_result.normalized_sha256)
                else:
                    step_record.output_sha256 = result.snapshot_raw_sha256
                    step_output_hashes.append(result.snapshot_raw_sha256)

            elif isinstance(step, ParseStep):
                step_record.input_sha256 = sha256_bytes(content_bytes)
                row_key = step.row_key or []
                parse_ok = False
                try:
                    if step.format == "html_table":
                        parsed_rows = execute_parse_html_table(
                            content_bytes, step.selector, step.row_key
                        )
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

                if not parse_ok or not parsed_rows:
                    from traceapi.core.self_heal import attempt_parse_recovery
                    recovery = attempt_parse_recovery(
                        content_bytes, step.format, getattr(step, "selector", None),
                        getattr(step, "jsonpath", None),
                    )
                    if recovery and recovery.get("rows"):
                        parsed_rows = recovery["rows"]
                        result.status = "degraded"
                        parse_ok = True

                # Cap parsed rows to avoid memory blowup on huge JSON/tables
                from traceapi.config import settings
                if isinstance(parsed_rows, list) and len(parsed_rows) > settings.parse_max_rows:
                    parsed_rows = parsed_rows[: settings.parse_max_rows]
                    if result.status != "degraded":
                        result.status = "degraded"

                parsed_hash = sha256_bytes(canonical_json(parsed_rows).encode())
                step_record.output_sha256 = parsed_hash
                step_output_hashes.append(parsed_hash)

            elif isinstance(step, TransformStep):
                step_record.input_sha256 = sha256_bytes(canonical_json(parsed_rows).encode())
                # "none" engine: pass through
                step_record.output_sha256 = step_record.input_sha256
                step_output_hashes.append(step_record.input_sha256)

            elif isinstance(step, OutputStep):
                step_record.input_sha256 = sha256_bytes(canonical_json(parsed_rows).encode())
                output_artifacts = execute_output(parsed_rows, step.formats, cas)
                for art in output_artifacts:
                    art_record = ArtifactRecord(
                        id=artifact_id(),
                        type=art.format,
                        sha256=art.sha256,
                        ref=art.sha256,
                        size_bytes=art.size_bytes,
                    )
                    result.artifacts.append(art_record)
                    artifact_sha256s.append(art.sha256)
                if output_artifacts:
                    final_output_sha256 = output_artifacts[0].sha256
                    step_record.output_sha256 = final_output_sha256
                step_output_hashes.append(final_output_sha256)

            elif isinstance(step, DiffStep):
                if step.enabled and previous_output is not None:
                    step_record.input_sha256 = sha256_bytes(
                        canonical_json(parsed_rows).encode()
                    )
                    # Apply noise filter if ignore_rules provided
                    from traceapi.core.noise_filter import IgnoreRules, filter_rows_for_diff
                    rules = IgnoreRules.from_dict(ignore_rules)
                    filtered_old = filter_rows_for_diff(previous_output, rules) if isinstance(previous_output, list) else previous_output
                    filtered_new = filter_rows_for_diff(parsed_rows, rules) if isinstance(parsed_rows, list) else parsed_rows

                    effective_key = row_key or previous_row_key or []
                    if step.mode == "table" and effective_key:
                        diff_result = execute_diff_table(
                            filtered_old, filtered_new, effective_key, cas
                        )
                    else:
                        diff_result = execute_diff_json(
                            filtered_old, filtered_new, cas
                        )

                    # Check significance threshold
                    from traceapi.core.noise_filter import is_significant
                    total_rows = len(parsed_rows) if isinstance(parsed_rows, list) else 1
                    if not is_significant(diff_result.diff_data, rules, total_rows):
                        step_record.status = "filtered"
                    else:
                        diff_art = ArtifactRecord(
                            id=artifact_id(),
                            type=f"diff_{step.mode}",
                            sha256=diff_result.diff_sha256,
                            ref=diff_result.diff_sha256,
                            size_bytes=len(diff_result.diff_bytes),
                        )
                        result.artifacts.append(diff_art)
                        artifact_sha256s.append(diff_result.diff_sha256)
                        step_record.output_sha256 = diff_result.diff_sha256
                        step_output_hashes.append(diff_result.diff_sha256)
                else:
                    step_record.status = "skipped"

            step_record.finished_at = _now_iso()
            result.steps.append(step_record)

        result.parsed_data = parsed_rows

        if not final_output_sha256 and parsed_rows:
            final_output_sha256 = sha256_bytes(canonical_json(parsed_rows).encode())

        result.run_sha256 = compute_run_sha256(
            snapshot_raw_sha256=result.snapshot_raw_sha256,
            spec_sha256=spec_sha256,
            step_output_hashes=step_output_hashes,
            final_output_sha256=final_output_sha256,
            artifact_sha256s=artifact_sha256s,
        )

        result.proof_id = proof_id()
        result.proof_sha256 = compute_proof_sha256(
            run_sha256=result.run_sha256,
            snapshot_raw_sha256=result.snapshot_raw_sha256,
            spec_sha256=spec_sha256,
            artifact_sha256s=artifact_sha256s,
        )

    except Exception as exc:
        result.status = "failed"
        result.error_code = type(exc).__name__
        result.error_detail = str(exc)
        logger.error("Pipeline failed: %s", traceback.format_exc())

    return result
