"""Pipeline specification model — immutable, versionable, hashable."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from traceapi.core.hashing import canonical_json, sha256_str


class FetchStep(BaseModel):
    type: Literal["fetch"] = "fetch"
    engine: Literal["http", "playwright"] = "http"
    timeout_ms: int = 15_000
    headers: dict[str, str] = Field(default_factory=dict)
    follow_redirects: bool = True


class SnapshotStep(BaseModel):
    type: Literal["snapshot"] = "snapshot"
    normalize: dict[str, Any] = Field(default_factory=dict)


class ParseStep(BaseModel):
    type: Literal["parse"] = "parse"
    format: Literal["html_table", "json", "css_select", "raw"] = "json"
    selector: str | None = None
    jsonpath: str | None = None
    row_key: list[str] = Field(default_factory=list)


class TransformStep(BaseModel):
    type: Literal["transform"] = "transform"
    engine: Literal["none", "safe_js"] = "none"
    code: str = "return rows"


class OutputStep(BaseModel):
    type: Literal["output"] = "output"
    formats: list[Literal["json", "csv"]] = Field(default_factory=lambda: ["json"])


class DiffStep(BaseModel):
    type: Literal["diff"] = "diff"
    enabled: bool = True
    mode: Literal["table", "json"] = "table"


StepSpec = FetchStep | SnapshotStep | ParseStep | TransformStep | OutputStep | DiffStep


class PipelineSpec(BaseModel):
    """Complete pipeline specification. Immutable once published."""

    pipeline_id: str | None = None
    version: int | None = None
    steps: list[StepSpec]
    limits: dict[str, Any] = Field(default_factory=lambda: {
        "max_bytes": 20_000_000,
        "max_duration_ms": 60_000,
    })

    def compute_sha256(self) -> str:
        obj = self.model_dump(mode="json")
        return sha256_str(canonical_json(obj))


def parse_pipeline_spec(spec_json: str | dict) -> PipelineSpec:
    if isinstance(spec_json, str):
        import json
        spec_json = json.loads(spec_json)
    return PipelineSpec.model_validate(spec_json)
