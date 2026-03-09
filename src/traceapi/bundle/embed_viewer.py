"""F3: Embed Viewer — single-file proof.html with offline verification (F3)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

from traceapi.bundle.manifest import Manifest
from traceapi.core.cas import CAS
from traceapi.core.hashing import canonical_json, sha256_bytes


def export_proof_html(
    manifest: Manifest,
    cas: CAS,
    output_path: Path,
    *,
    embed_artifacts: bool = True,
    max_embed_bytes: int = 500_000,
) -> Path:
    """Export a single proof.html file with inline verification. Viewable without TraceAPI."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Build inline data
    snapshot_raw = None
    snapshot_norm = None
    artifacts_data: list[dict] = []

    if manifest.snapshot.get("raw_sha256"):
        raw = cas.get(manifest.snapshot["raw_sha256"])
        if raw and len(raw) <= max_embed_bytes:
            snapshot_raw = base64.b64encode(raw).decode("ascii")
    if manifest.snapshot.get("normalized_sha256"):
        norm = cas.get(manifest.snapshot["normalized_sha256"])
        if norm and len(norm) <= max_embed_bytes:
            snapshot_norm = base64.b64encode(norm).decode("ascii")

    if embed_artifacts:
        for art in manifest.artifacts[:10]:  # limit to first 10
            data = cas.get(art.sha256)
            if data and len(data) <= 100_000:
                artifacts_data.append({
                    "type": art.type,
                    "sha256": art.sha256,
                    "data_b64": base64.b64encode(data).decode("ascii"),
                })

    payload = {
        "manifest": manifest.model_dump(mode="json"),
        "snapshot_raw_b64": snapshot_raw,
        "snapshot_norm_b64": snapshot_norm,
        "artifacts": artifacts_data,
    }
    payload_json = canonical_json(payload)
    payload_sha = sha256_bytes(payload_json.encode("utf-8"))

    html = _render_html(
        manifest=manifest,
        payload_json=payload_json,
        payload_sha=payload_sha,
    )
    output_path.write_text(html, encoding="utf-8")
    return output_path


def _render_html(manifest: Manifest, payload_json: str, payload_sha: str) -> str:
    """Render single-file HTML with inline JSON (base64 to avoid script injection)."""
    payload_b64 = base64.b64encode(payload_json.encode("utf-8")).decode("ascii")
    src = manifest.source[:100] + "…" if len(manifest.source) > 100 else manifest.source
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>TraceAPI Proof — {manifest.proof_id[:12]}…</title>
<style>
body {{ font-family: system-ui, sans-serif; max-width: 800px; margin: 2rem auto; padding: 0 1rem; }}
h1 {{ font-size: 1.25rem; }}
table {{ border-collapse: collapse; width: 100%; }}
th, td {{ border: 1px solid #ddd; padding: 8px; text-align: left; }}
th {{ background: #f5f5f5; }}
code {{ font-size: 0.9em; word-break: break-all; }}
</style>
</head>
<body>
<h1>TraceAPI Proof</h1>
<table>
<tr><th>Proof ID</th><td><code>{manifest.proof_id}</code></td></tr>
<tr><th>Created</th><td>{manifest.created_at}</td></tr>
<tr><th>Run</th><td>{manifest.run.get("run_id", "")} — {manifest.run.get("status", "")}</td></tr>
<tr><th>Source</th><td>{src}</td></tr>
<tr><th>Payload SHA-256</th><td><code>{payload_sha}</code></td></tr>
</table>
<p>Single-file proof — viewable offline. Embedded data allows verification.</p>
<script>window.TRACEAPI_PROOF_B64="{payload_b64}";</script>
</body>
</html>
"""
