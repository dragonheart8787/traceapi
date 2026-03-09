"""Self-Healing Pipelines — detect structural changes and attempt recovery.

When a parse step fails (e.g. HTML table not found, JSON path invalid):
  1. Try alternative selectors / paths
  2. Re-detect content structure
  3. If recovered, mark run as 'degraded' (evidence_level = 1) instead of failed
  4. Log what changed for the user to review
"""

from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

FALLBACK_SELECTORS = [
    "table",
    "table:first-of-type",
    "table:nth-of-type(2)",
    ".data-table",
    "#main table",
    "[role=table]",
]

FALLBACK_JSONPATHS = [
    None,  # root
    "$.data",
    "$.results",
    "$.items",
    "$.records",
    "$.response",
    "$.rows",
    "$.list",
    "$.entries",
    "$.payload",
]


def attempt_parse_recovery(
    content_bytes: bytes,
    original_format: str,
    original_selector: str | None,
    original_jsonpath: str | None,
) -> dict[str, Any] | None:
    """Try alternative parse strategies when the original fails.

    Returns: {
        "format": str,
        "selector": str | None,
        "jsonpath": str | None,
        "rows": list[dict],
        "recovery_method": str,
    } or None if all attempts fail.
    """
    if original_format in ("json", "raw"):
        return _try_json_recovery(content_bytes, original_jsonpath)
    elif original_format == "html_table":
        return _try_html_recovery(content_bytes, original_selector)
    return None


def _try_json_recovery(content_bytes: bytes, original_jsonpath: str | None) -> dict | None:
    try:
        data = json.loads(content_bytes)
    except Exception:
        return None

    for jp in FALLBACK_JSONPATHS:
        if jp == original_jsonpath:
            continue
        try:
            from traceapi.engine.steps.parse_json import execute_parse_json
            if jp:
                from traceapi.engine.steps.parse_json import _simple_jsonpath
                extracted = _simple_jsonpath(data, jp)
            else:
                extracted = data

            if isinstance(extracted, list) and extracted and isinstance(extracted[0], dict):
                logger.info("Self-heal: recovered JSON with path %s (was %s)", jp, original_jsonpath)
                return {
                    "format": "json",
                    "selector": None,
                    "jsonpath": jp,
                    "rows": extracted,
                    "recovery_method": f"jsonpath_fallback:{jp or 'root'}",
                }
        except Exception:
            continue
    return None


def _try_html_recovery(content_bytes: bytes, original_selector: str | None) -> dict | None:
    for sel in FALLBACK_SELECTORS:
        if sel == original_selector:
            continue
        try:
            from traceapi.engine.steps.parse_html_table import execute_parse_html_table
            rows = execute_parse_html_table(content_bytes, sel, [])
            if rows and isinstance(rows, list) and len(rows) > 0:
                logger.info("Self-heal: recovered HTML with selector '%s' (was '%s')", sel, original_selector)
                return {
                    "format": "html_table",
                    "selector": sel,
                    "jsonpath": None,
                    "rows": rows,
                    "recovery_method": f"selector_fallback:{sel}",
                }
        except Exception:
            continue
    return None


def build_heal_report(
    original_format: str,
    original_selector: str | None,
    original_jsonpath: str | None,
    recovery: dict[str, Any],
) -> dict[str, Any]:
    """Produce a human-readable report of what the self-heal did."""
    return {
        "healed": True,
        "original": {
            "format": original_format,
            "selector": original_selector,
            "jsonpath": original_jsonpath,
        },
        "recovered": {
            "format": recovery["format"],
            "selector": recovery.get("selector"),
            "jsonpath": recovery.get("jsonpath"),
        },
        "method": recovery["recovery_method"],
        "rows_recovered": len(recovery.get("rows", [])),
        "recommendation": "Review the recovered pipeline and update if the source structure permanently changed.",
    }
