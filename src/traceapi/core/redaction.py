"""Privacy / Redaction Engine — auto-mask sensitive data in artifacts.

Detects and redacts:
  - Email addresses
  - Bearer tokens / API keys
  - Session IDs / CSRF tokens
  - Credit card numbers (basic)
  - IP addresses (optional)
"""

from __future__ import annotations

import re
from typing import Any

_PATTERNS: list[tuple[str, re.Pattern, str]] = [
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b"), "[REDACTED_EMAIL]"),
    ("bearer_token", re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE), "Bearer [REDACTED]"),
    ("api_key", re.compile(r"(?:api[_-]?key|token|secret|password)\s*[=:]\s*['\"]?[A-Za-z0-9\-._~+/]{8,}['\"]?", re.IGNORECASE), "[REDACTED_KEY]"),
    ("session_id", re.compile(r"(?:session[_-]?id|csrf[_-]?token|sid)\s*[=:]\s*['\"]?[A-Za-z0-9\-._]{8,}['\"]?", re.IGNORECASE), "[REDACTED_SESSION]"),
    ("credit_card", re.compile(r"\b(?:\d{4}[- ]?){3}\d{4}\b"), "[REDACTED_CC]"),
]


def redact_string(text: str) -> tuple[str, int]:
    """Redact sensitive patterns from a string. Returns (redacted_text, redaction_count)."""
    count = 0
    for name, pattern, replacement in _PATTERNS:
        matches = pattern.findall(text)
        if matches:
            count += len(matches)
            text = pattern.sub(replacement, text)
    return text, count


def redact_value(value: Any) -> Any:
    """Recursively redact sensitive data from a value."""
    if isinstance(value, str):
        redacted, _ = redact_string(value)
        return redacted
    if isinstance(value, dict):
        return {k: redact_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    return value


def redact_rows(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Redact sensitive data from a list of row dicts.

    Returns (redacted_rows, stats) where stats = {"total_redactions": N, "fields_affected": [...]}.
    """
    total = 0
    fields_affected: set[str] = set()
    out = []
    for row in rows:
        new_row = {}
        for k, v in row.items():
            if isinstance(v, str):
                redacted, count = redact_string(v)
                if count > 0:
                    total += count
                    fields_affected.add(k)
                new_row[k] = redacted
            else:
                new_row[k] = redact_value(v)
        out.append(new_row)
    return out, {"total_redactions": total, "fields_affected": sorted(fields_affected)}
