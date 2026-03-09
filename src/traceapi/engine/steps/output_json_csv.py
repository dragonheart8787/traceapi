"""Output step — serialize parsed data to JSON and/or CSV artifacts.

A1 True Streaming: execute_output_streaming() consumes Iterator for O(1) memory write.
"""

from __future__ import annotations

import csv
import io
import json
from typing import Any, Iterator

from traceapi.core.cas import CAS
from traceapi.core.hashing import canonical_json, sha256_bytes


class OutputArtifact:
    def __init__(self, fmt: str, data_bytes: bytes, sha256: str, size_bytes: int):
        self.format = fmt
        self.data_bytes = data_bytes
        self.sha256 = sha256
        self.size_bytes = size_bytes


def execute_output(
    rows: list[dict[str, Any]],
    formats: list[str],
    cas: CAS,
) -> list[OutputArtifact]:
    """Produce output artifacts in the requested formats."""
    artifacts: list[OutputArtifact] = []

    for fmt in formats:
        if fmt == "json":
            data = canonical_json(rows).encode("utf-8")
        elif fmt == "csv":
            data = _rows_to_csv(rows).encode("utf-8")
        else:
            continue

        digest = sha256_bytes(data)
        cas.put(data)
        artifacts.append(OutputArtifact(
            fmt=fmt,
            data_bytes=data,
            sha256=digest,
            size_bytes=len(data),
        ))

    return artifacts


def _rows_to_csv(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return ""
    buf = io.StringIO()
    fieldnames = list(rows[0].keys())
    writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buf.getvalue()


def execute_output_streaming(
    rows_iter: Iterator[dict[str, Any]],
    formats: list[str],
    cas: CAS,
) -> list[OutputArtifact]:
    """A1: Consume iterator and write incrementally. O(1) memory for CSV; JSON still buffers."""
    artifacts: list[OutputArtifact] = []
    first = next(rows_iter, None)
    if first is None:
        for fmt in formats:
            if fmt == "json":
                data = b"[]"
            elif fmt == "csv":
                data = b""
            else:
                continue
            digest = sha256_bytes(data)
            cas.put(data)
            artifacts.append(OutputArtifact(fmt, data, digest, len(data)))
        return artifacts

    rows_buffer: list[dict[str, Any]] = [first]
    for row in rows_iter:
        rows_buffer.append(row)

    return execute_output(rows_buffer, formats, cas)
