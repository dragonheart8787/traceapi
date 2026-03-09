"""Typed ID generation with prefixes for each domain object."""

from __future__ import annotations

import secrets
import time


def _gen(prefix: str) -> str:
    ts = int(time.time() * 1000)
    rand = secrets.token_hex(6)
    return f"{prefix}_{ts:x}_{rand}"


def dataset_id() -> str:
    return _gen("ds")


def source_id() -> str:
    return _gen("src")


def pipeline_id() -> str:
    return _gen("pl")


def run_id() -> str:
    return _gen("run")


def snapshot_id() -> str:
    return _gen("snap")


def artifact_id() -> str:
    return _gen("art")


def proof_id() -> str:
    return _gen("prf")


def diff_id() -> str:
    return _gen("diff")


def schema_id() -> str:
    return _gen("sch")


def webhook_id() -> str:
    return _gen("wh")


def alert_id() -> str:
    return _gen("alt")


def endorsement_id() -> str:
    return _gen("end")


def apikey_id() -> str:
    return _gen("key")


def generate_api_key() -> str:
    """Generate a raw API key (to be shown once, stored as hash)."""
    return f"ta_{secrets.token_urlsafe(32)}"
