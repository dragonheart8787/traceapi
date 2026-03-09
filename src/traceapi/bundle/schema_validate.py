"""Validate manifest against JSON Schema (strict/lenient)."""

from __future__ import annotations

import importlib.resources
import json
from pathlib import Path
from typing import Any, Literal

SCHEMA_VERSIONS = ("1.0", "1.1")


def _load_schema(version: str) -> dict[str, Any]:
    pkg = "traceapi.bundle.schemas"
    # 1.0 -> manifest_schema_v1_0.json, 1.1 -> manifest_schema_v1_1.json
    name = f"manifest_schema_v{version.replace('.', '_')}.json"
    try:
        ref = importlib.resources.files(pkg)
        if hasattr(ref, "joinpath"):
            data = (ref / name).read_text(encoding="utf-8")
        else:
            data = importlib.resources.read_text(pkg, name, encoding="utf-8")
    except Exception as e:
        raise ValueError(f"Schema version {version} not found: {e}") from e
    return json.loads(data)


def validate_manifest_schema(
    manifest_data: dict[str, Any],
    mode: Literal["strict", "lenient"],
    schema_version: str = "1.0",
) -> tuple[bool, list[str]]:
    """
    Validate manifest against JSON Schema.
    - strict: full schema validation; unknown fields may error depending on schema.
    - lenient: only check required fields and hash format; ignore unknown fields.
    Returns (valid, list of error messages).
    """
    errors: list[str] = []

    if mode == "lenient":
        for key in ("proof_id", "created_at", "proof_sha256"):
            if key not in manifest_data:
                errors.append(f"Missing required field: {key}")
        if manifest_data.get("proof_sha256") and len(manifest_data["proof_sha256"]) != 64:
            errors.append("proof_sha256 must be 64 hex chars")
        for art in manifest_data.get("artifacts", []):
            h = art.get("sha256")
            if h and len(h) != 64:
                errors.append(f"Artifact sha256 invalid: {h[:20]}...")
        return (len(errors) == 0, errors)

    # strict: use jsonschema
    try:
        import jsonschema
    except ImportError:
        errors.append("Strict validation requires jsonschema")
        return (False, errors)

    schema = _load_schema(schema_version)
    # Allow additional properties for forward compatibility
    schema = dict(schema)
    if "additionalProperties" not in schema:
        schema["additionalProperties"] = True

    try:
        jsonschema.validate(instance=manifest_data, schema=schema)
        return (True, [])
    except jsonschema.ValidationError as e:
        return (False, [getattr(e, "message", str(e))])
    except Exception as e:
        return (False, [str(e)])
