"""Auto-detect content type and build optimal pipeline spec from a URL response."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse


def slugify_url(url: str) -> str:
    """Derive a dataset slug from a URL."""
    parsed = urlparse(url)
    host = parsed.hostname or "unknown"
    host = host.replace("www.", "")
    path = parsed.path.strip("/").replace("/", "-").replace(".", "-")
    slug = f"{host}-{path}" if path else host
    slug = re.sub(r"[^a-z0-9_-]", "-", slug.lower())
    slug = re.sub(r"-+", "-", slug).strip("-")
    return slug[:80] or "auto"


def detect_pipeline_spec(
    content_type: str,
    body: bytes,
    url: str,
) -> dict[str, Any]:
    """Analyze response content_type + body and return a pipeline spec dict.

    Returns a dict with keys:
      parse_format, jsonpath, selector, row_key, detected_type, sample_fields
    """
    ct = (content_type or "").lower()
    result: dict[str, Any] = {
        "parse_format": "raw",
        "jsonpath": None,
        "selector": None,
        "row_key": [],
        "detected_type": "unknown",
        "sample_fields": [],
    }

    if "json" in ct or _looks_like_json(body):
        result["detected_type"] = "json_api"
        result["parse_format"] = "json"
        _analyse_json(body, result)
    elif "html" in ct or body.lstrip().startswith(b"<"):
        result["detected_type"] = "html_page"
        result["parse_format"] = "html_table"
        _analyse_html(body, result)
    elif "xml" in ct:
        result["detected_type"] = "xml"
        result["parse_format"] = "raw"
    elif "csv" in ct or "text/plain" in ct:
        result["detected_type"] = "text"
        result["parse_format"] = "raw"
    else:
        result["detected_type"] = "binary"
        result["parse_format"] = "raw"

    return result


def build_steps_from_detection(det: dict[str, Any], engine: str = "http") -> list[dict]:
    """Turn detection result into a pipeline step list."""
    steps: list[dict] = [{"type": "fetch", "engine": engine}]

    parse_step: dict[str, Any] = {"type": "parse", "format": det["parse_format"]}
    if det.get("jsonpath"):
        parse_step["jsonpath"] = det["jsonpath"]
    if det.get("selector"):
        parse_step["selector"] = det["selector"]
    if det.get("row_key"):
        parse_step["row_key"] = det["row_key"]
    steps.append(parse_step)

    steps.append({"type": "output", "formats": ["json"]})
    steps.append({"type": "diff", "enabled": True, "mode": "json"})
    return steps


# --------------- helpers ---------------

def _looks_like_json(body: bytes) -> bool:
    stripped = body.lstrip()
    return stripped[:1] in (b"[", b"{")


def _analyse_json(body: bytes, result: dict) -> None:
    import json
    try:
        data = json.loads(body)
    except Exception:
        return

    rows = None
    jsonpath = None

    if isinstance(data, list) and data and isinstance(data[0], dict):
        rows = data
    elif isinstance(data, dict):
        for key in ("data", "results", "items", "records", "rows", "entries", "list", "response"):
            val = data.get(key)
            if isinstance(val, list) and val and isinstance(val[0], dict):
                rows = val
                jsonpath = f"$.{key}"
                break
        if rows is None and len(data) > 0:
            for k, v in data.items():
                if isinstance(v, list) and v and isinstance(v[0], dict):
                    rows = v
                    jsonpath = f"$.{k}"
                    break

    if rows:
        result["jsonpath"] = jsonpath
        fields = list(rows[0].keys())
        result["sample_fields"] = fields[:20]
        for candidate in ("id", "ID", "Id", "key", "name", "slug", "code", "symbol"):
            if candidate in fields:
                result["row_key"] = [candidate]
                break


def _analyse_html(body: bytes, result: dict) -> None:
    text = body.decode("utf-8", errors="replace")
    tables = re.findall(r"<table[^>]*>", text, re.IGNORECASE)
    if tables:
        result["selector"] = "table"
        if len(tables) > 1:
            result["selector"] = "table:first-of-type"
    else:
        result["parse_format"] = "raw"
