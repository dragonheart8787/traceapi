"""JSON parse step — extract structured data. Supports streaming for large payloads to avoid OOM.

A1 True Streaming: parse_json_iter() returns Iterator[dict] for early-stop and O(1) memory during iteration.
"""

from __future__ import annotations

import io
import json
import re
from typing import Any, Iterator

from traceapi.config import settings


def _simple_jsonpath(data: Any, path: str) -> Any:
    """Minimal JSONPath implementation supporting dot notation and array indices."""
    if path.startswith("$"):
        path = path[1:]
    if path.startswith("."):
        path = path[1:]

    current = data
    for part in re.split(r"\.(?![^\[]*\])", path):
        if not part:
            continue
        match = re.match(r"^(\w+)\[(\d+)\]$", part)
        if match:
            key, idx = match.group(1), int(match.group(2))
            current = current[key][idx]
        else:
            current = current[part]
    return current


def _jsonpath_to_ijson_prefix(jsonpath: str) -> str | None:
    """Convert jsonpath like $.data.items to ijson prefix data.item. Returns None if not array path."""
    if not jsonpath or not jsonpath.strip():
        return "item"  # root array
    path = jsonpath.replace("$", "").strip()
    if path.startswith("."):
        path = path[1:]
    if not path:
        return "item"
    # ijson uses "item" for array elements; path data.results -> data.results.item
    return f"{path}.item"


def _stream_parse_json(
    raw_bytes: bytes,
    jsonpath: str | None,
    max_rows: int,
) -> tuple[list[dict[str, Any]], bool]:
    """Stream parse with ijson. Returns (rows, truncated). O(1) memory for array iteration."""
    try:
        import ijson
    except ImportError:
        return [], False

    prefix = _jsonpath_to_ijson_prefix(jsonpath or "")
    stream = io.BytesIO(raw_bytes)
    rows: list[dict[str, Any]] = []
    truncated = False

    try:
        for obj in ijson.items(stream, prefix):
            if len(rows) >= max_rows:
                truncated = True
                break
            if isinstance(obj, dict):
                rows.append(obj)
            else:
                rows.append({"value": obj})
    except (ijson.JSONError, ValueError):
        return [], False

    return rows, truncated


def parse_json_iter(
    raw_bytes: bytes,
    jsonpath: str | None = None,
    max_rows: int | None = None,
) -> Iterator[dict[str, Any]]:
    """A1: Yield rows as Iterator for streaming pipeline. Early stop when max_rows reached."""
    max_rows = max_rows or settings.parse_max_rows
    try:
        import ijson
    except ImportError:
        data = json.loads(raw_bytes.decode("utf-8"))
        if jsonpath:
            data = _simple_jsonpath(data, jsonpath)
        if isinstance(data, dict):
            yield data
            return
        if isinstance(data, list):
            for i, obj in enumerate(data):
                if i >= max_rows:
                    return
                yield obj if isinstance(obj, dict) else {"value": obj}
            return
        yield {"value": data}
        return

    prefix = _jsonpath_to_ijson_prefix(jsonpath or "")
    stream = io.BytesIO(raw_bytes)
    count = 0
    try:
        for obj in ijson.items(stream, prefix):
            if count >= max_rows:
                return
            yield obj if isinstance(obj, dict) else {"value": obj}
            count += 1
    except (ijson.JSONError, ValueError):
        return


def execute_parse_json(
    raw_bytes: bytes,
    jsonpath: str | None = None,
    max_rows: int | None = None,
) -> list[dict[str, Any]] | Any:
    """Parse JSON. Uses streaming (ijson) when payload > parse_stream_threshold to avoid OOM."""
    max_rows = max_rows or settings.parse_max_rows
    threshold = getattr(settings, "parse_stream_threshold", 1_000_000)

    if len(raw_bytes) > threshold:
        rows, _ = _stream_parse_json(raw_bytes, jsonpath, max_rows)
        if rows:
            return rows

    data = json.loads(raw_bytes.decode("utf-8"))
    if jsonpath:
        data = _simple_jsonpath(data, jsonpath)

    if isinstance(data, dict):
        return [data]
    if isinstance(data, list):
        return data[:max_rows] if len(data) > max_rows else data
    return [{"value": data}]
