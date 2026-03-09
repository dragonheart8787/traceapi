"""Proof URI protocol: traceapi://proof/<proof_sha256>?id=<proof_id>."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

PROOF_URI_SCHEME = "traceapi"
PROOF_URI_PREFIX = f"{PROOF_URI_SCHEME}://proof/"


def parse_proof_uri(uri: str) -> tuple[str | None, str | None]:
    """
    Parse traceapi://proof/<proof_sha256>?id=<proof_id>.
    Returns (proof_sha256, proof_id). proof_id is optional from query.
    """
    uri = uri.strip()
    if not uri.lower().startswith(PROOF_URI_PREFIX):
        return (None, None)

    rest = uri[len(PROOF_URI_PREFIX) :].strip()
    if not rest:
        return (None, None)

    path_part = rest.split("?")[0].strip()
    query_part = "?" in rest and rest.split("?", 1)[1] or ""

    proof_sha256 = path_part if re.match(r"^[a-f0-9]{64}$", path_part) else None
    proof_id = None
    if query_part:
        qs = parse_qs(query_part)
        ids = qs.get("id", [])
        if ids:
            proof_id = ids[0].strip()

    return (proof_sha256, proof_id)


def build_proof_uri(proof_sha256: str, proof_id: str | None = None) -> str:
    """Build traceapi://proof/<sha256>?id=<proof_id>."""
    base = f"{PROOF_URI_PREFIX}{proof_sha256}"
    if proof_id:
        return f"{base}?id={proof_id}"
    return base
