"""Sanitize artifacts for public sharing — strip secrets, cookies, auth headers."""

from __future__ import annotations

import re
from typing import Any

SENSITIVE_HEADER_PATTERNS = [
    re.compile(r"^(authorization|cookie|set-cookie|x-api-key|x-auth-token)$", re.IGNORECASE),
]

SENSITIVE_QUERY_PARAMS = {"api_key", "apikey", "token", "secret", "password", "key", "access_token"}


def sanitize_headers(headers: dict[str, str]) -> dict[str, str]:
    """Remove sensitive headers."""
    result = {}
    for k, v in headers.items():
        if any(p.match(k) for p in SENSITIVE_HEADER_PATTERNS):
            result[k] = "[REDACTED]"
        else:
            result[k] = v
    return result


def sanitize_url(url: str) -> str:
    """Redact sensitive query parameters from a URL."""
    from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

    parsed = urlparse(url)
    params = parse_qs(parsed.query, keep_blank_values=True)
    cleaned: dict[str, Any] = {}
    for k, v in params.items():
        if k.lower() in SENSITIVE_QUERY_PARAMS:
            cleaned[k] = ["[REDACTED]"]
        else:
            cleaned[k] = v
    new_query = urlencode(cleaned, doseq=True)
    return urlunparse(parsed._replace(query=new_query))


def sanitize_fetch_meta(meta: dict[str, Any]) -> dict[str, Any]:
    """Sanitize fetch metadata for public artifacts."""
    result = dict(meta)
    if "url" in result:
        result["url"] = sanitize_url(result["url"])
    if "url_final" in result:
        result["url_final"] = sanitize_url(result["url_final"])
    if "headers" in result and isinstance(result["headers"], dict):
        result["headers"] = sanitize_headers(result["headers"])
    if "request_headers" in result and isinstance(result["request_headers"], dict):
        result["request_headers"] = sanitize_headers(result["request_headers"])
    return result
