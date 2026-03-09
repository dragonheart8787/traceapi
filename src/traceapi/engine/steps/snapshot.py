"""Snapshot step — normalize raw content and compute normalized hash."""

from __future__ import annotations

import re

from traceapi.core.cas import CAS
from traceapi.core.hashing import sha256_bytes
from traceapi.engine.pipeline_spec import SnapshotStep


class SnapshotResult:
    def __init__(self, normalized_bytes: bytes, normalized_sha256: str | None):
        self.normalized_bytes = normalized_bytes
        self.normalized_sha256 = normalized_sha256


def _strip_html_elements(html: str, selectors: list[str]) -> str:
    """Very basic removal of HTML elements by tag/class patterns.

    For production use, an HTML parser (lxml/BeautifulSoup) would be better.
    """
    for sel in selectors:
        sel = re.escape(sel.lstrip(".#"))
        html = re.sub(
            rf'<[^>]*(?:class|id)\s*=\s*["\'][^"\']*{sel}[^"\']*["\'][^>]*>.*?</[^>]+>',
            "",
            html,
            flags=re.DOTALL | re.IGNORECASE,
        )
    return html


def execute_snapshot(
    raw_bytes: bytes,
    step: SnapshotStep,
    cas: CAS,
) -> SnapshotResult:
    """Optionally normalize raw content (strip ads, scripts, timestamps)."""
    normalize_config = step.normalize
    if not normalize_config:
        return SnapshotResult(normalized_bytes=raw_bytes, normalized_sha256=None)

    text = raw_bytes.decode("utf-8", errors="replace")

    if normalize_config.get("strip_scripts"):
        text = re.sub(r"<script[^>]*>.*?</script>", "", text, flags=re.DOTALL | re.IGNORECASE)

    ignore_selectors = normalize_config.get("ignore_selectors", [])
    if ignore_selectors:
        text = _strip_html_elements(text, ignore_selectors)

    normalized = text.encode("utf-8")
    digest = sha256_bytes(normalized)
    cas.put(normalized)

    return SnapshotResult(normalized_bytes=normalized, normalized_sha256=digest)
