"""Tests for the pipeline engine steps."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from traceapi.core.cas import CAS
from traceapi.engine.pipeline_spec import PipelineSpec, parse_pipeline_spec
from traceapi.engine.steps.diff_json import execute_diff_json
from traceapi.engine.steps.diff_table import execute_diff_table
from traceapi.engine.steps.output_json_csv import execute_output
from traceapi.engine.steps.parse_html_table import execute_parse_html_table
from traceapi.engine.steps.parse_json import execute_parse_json


@pytest.fixture
def cas():
    with tempfile.TemporaryDirectory() as tmp:
        yield CAS(Path(tmp))


class TestPipelineSpec:
    def test_parse_spec(self):
        spec = parse_pipeline_spec({
            "steps": [
                {"type": "fetch", "engine": "http"},
                {"type": "parse", "format": "json"},
                {"type": "output", "formats": ["json", "csv"]},
            ],
        })
        assert len(spec.steps) == 3
        assert spec.steps[0].type == "fetch"

    def test_spec_sha256_deterministic(self):
        s1 = parse_pipeline_spec({"steps": [{"type": "fetch"}]})
        s2 = parse_pipeline_spec({"steps": [{"type": "fetch"}]})
        assert s1.compute_sha256() == s2.compute_sha256()

    def test_spec_sha256_changes_on_diff(self):
        s1 = parse_pipeline_spec({"steps": [{"type": "fetch"}]})
        s2 = parse_pipeline_spec({"steps": [{"type": "fetch", "timeout_ms": 5000}]})
        assert s1.compute_sha256() != s2.compute_sha256()


class TestParseJson:
    def test_parse_array(self):
        data = json.dumps([{"id": 1}, {"id": 2}]).encode()
        result = execute_parse_json(data)
        assert len(result) == 2

    def test_parse_object(self):
        data = json.dumps({"key": "val"}).encode()
        result = execute_parse_json(data)
        assert result == [{"key": "val"}]

    def test_jsonpath(self):
        data = json.dumps({"data": {"items": [1, 2, 3]}}).encode()
        result = execute_parse_json(data, "$.data.items")
        assert result == [1, 2, 3]


class TestParseHtmlTable:
    def test_simple_table(self):
        html = """
        <table>
            <tr><th>Name</th><th>Age</th></tr>
            <tr><td>Alice</td><td>30</td></tr>
            <tr><td>Bob</td><td>25</td></tr>
        </table>
        """.encode()
        rows = execute_parse_html_table(html)
        assert len(rows) == 2
        assert rows[0]["Name"] == "Alice"

    def test_no_table(self):
        html = b"<p>No table here</p>"
        rows = execute_parse_html_table(html)
        assert rows == []


class TestOutput:
    def test_json_output(self, cas):
        rows = [{"id": 1, "name": "test"}]
        arts = execute_output(rows, ["json"], cas)
        assert len(arts) == 1
        assert arts[0].format == "json"
        assert cas.exists(arts[0].sha256)

    def test_csv_output(self, cas):
        rows = [{"id": 1, "name": "Alice"}, {"id": 2, "name": "Bob"}]
        arts = execute_output(rows, ["csv"], cas)
        assert len(arts) == 1
        data = cas.get(arts[0].sha256).decode()
        assert "Alice" in data
        assert "Bob" in data

    def test_multi_format(self, cas):
        rows = [{"a": 1}]
        arts = execute_output(rows, ["json", "csv"], cas)
        assert len(arts) == 2


class TestDiffJson:
    def test_no_diff(self, cas):
        old = {"a": 1}
        new = {"a": 1}
        result = execute_diff_json(old, new, cas)
        assert result.diff_data["total_changes"] == 0

    def test_added_key(self, cas):
        old = {"a": 1}
        new = {"a": 1, "b": 2}
        result = execute_diff_json(old, new, cas)
        assert result.diff_data["summary"]["added"] == 1

    def test_removed_key(self, cas):
        old = {"a": 1, "b": 2}
        new = {"a": 1}
        result = execute_diff_json(old, new, cas)
        assert result.diff_data["summary"]["removed"] == 1


class TestDiffTable:
    def test_added_row(self, cas):
        old = [{"id": "1", "val": "a"}]
        new = [{"id": "1", "val": "a"}, {"id": "2", "val": "b"}]
        result = execute_diff_table(old, new, ["id"], cas)
        assert result.diff_data["summary"]["added"] == 1
        assert result.diff_data["summary"]["removed"] == 0

    def test_removed_row(self, cas):
        old = [{"id": "1"}, {"id": "2"}]
        new = [{"id": "1"}]
        result = execute_diff_table(old, new, ["id"], cas)
        assert result.diff_data["summary"]["removed"] == 1

    def test_modified_cell(self, cas):
        old = [{"id": "1", "val": "old"}]
        new = [{"id": "1", "val": "new"}]
        result = execute_diff_table(old, new, ["id"], cas)
        assert result.diff_data["summary"]["modified"] == 1
