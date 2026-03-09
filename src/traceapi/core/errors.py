"""Error taxonomy and retry strategy for pipeline execution."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class ErrorCategory(str, Enum):
    FETCH = "fetch"
    PARSE = "parse"
    TRANSFORM = "transform"
    DIFF = "diff"
    STORAGE = "storage"
    QUOTA = "quota"
    SECURITY = "security"
    SYSTEM = "system"


@dataclass(frozen=True)
class ErrorSpec:
    code: str
    category: ErrorCategory
    retryable: bool
    max_retries: int
    base_delay_ms: int
    description: str


ERROR_REGISTRY: dict[str, ErrorSpec] = {
    "FETCH_TIMEOUT": ErrorSpec(
        code="FETCH_TIMEOUT", category=ErrorCategory.FETCH,
        retryable=True, max_retries=3, base_delay_ms=5000,
        description="HTTP request timed out",
    ),
    "FETCH_CONNECTION_ERROR": ErrorSpec(
        code="FETCH_CONNECTION_ERROR", category=ErrorCategory.FETCH,
        retryable=True, max_retries=3, base_delay_ms=10000,
        description="Connection failed (DNS, network, refused)",
    ),
    "FETCH_HTTP_4XX": ErrorSpec(
        code="FETCH_HTTP_4XX", category=ErrorCategory.FETCH,
        retryable=False, max_retries=0, base_delay_ms=0,
        description="HTTP client error (4xx)",
    ),
    "FETCH_HTTP_429": ErrorSpec(
        code="FETCH_HTTP_429", category=ErrorCategory.FETCH,
        retryable=True, max_retries=5, base_delay_ms=30000,
        description="Rate limited by target server",
    ),
    "FETCH_HTTP_5XX": ErrorSpec(
        code="FETCH_HTTP_5XX", category=ErrorCategory.FETCH,
        retryable=True, max_retries=3, base_delay_ms=15000,
        description="HTTP server error (5xx)",
    ),
    "FETCH_BLOCKED": ErrorSpec(
        code="FETCH_BLOCKED", category=ErrorCategory.SECURITY,
        retryable=False, max_retries=0, base_delay_ms=0,
        description="URL blocked by SSRF protection",
    ),
    "FETCH_TOO_LARGE": ErrorSpec(
        code="FETCH_TOO_LARGE", category=ErrorCategory.FETCH,
        retryable=False, max_retries=0, base_delay_ms=0,
        description="Response exceeded max_bytes limit",
    ),
    "FETCH_CAPTCHA_DETECTED": ErrorSpec(
        code="FETCH_CAPTCHA_DETECTED", category=ErrorCategory.FETCH,
        retryable=False, max_retries=0, base_delay_ms=0,
        description="CAPTCHA or access-denied page detected",
    ),
    "PARSE_EMPTY": ErrorSpec(
        code="PARSE_EMPTY", category=ErrorCategory.PARSE,
        retryable=True, max_retries=2, base_delay_ms=10000,
        description="Parser produced no rows/data",
    ),
    "PARSE_INVALID_JSON": ErrorSpec(
        code="PARSE_INVALID_JSON", category=ErrorCategory.PARSE,
        retryable=False, max_retries=0, base_delay_ms=0,
        description="Failed to parse JSON content",
    ),
    "PARSE_NO_TABLE": ErrorSpec(
        code="PARSE_NO_TABLE", category=ErrorCategory.PARSE,
        retryable=True, max_retries=2, base_delay_ms=10000,
        description="No HTML table found matching selector",
    ),
    "DOM_CHANGED": ErrorSpec(
        code="DOM_CHANGED", category=ErrorCategory.PARSE,
        retryable=True, max_retries=1, base_delay_ms=60000,
        description="Page structure changed — selector no longer matches",
    ),
    "TRANSFORM_ERROR": ErrorSpec(
        code="TRANSFORM_ERROR", category=ErrorCategory.TRANSFORM,
        retryable=False, max_retries=0, base_delay_ms=0,
        description="Transform step execution failed",
    ),
    "DIFF_ERROR": ErrorSpec(
        code="DIFF_ERROR", category=ErrorCategory.DIFF,
        retryable=False, max_retries=0, base_delay_ms=0,
        description="Diff computation failed",
    ),
    "QUOTA_EXCEEDED": ErrorSpec(
        code="QUOTA_EXCEEDED", category=ErrorCategory.QUOTA,
        retryable=False, max_retries=0, base_delay_ms=0,
        description="Resource quota exceeded",
    ),
    "RUN_TIMEOUT": ErrorSpec(
        code="RUN_TIMEOUT", category=ErrorCategory.SYSTEM,
        retryable=True, max_retries=1, base_delay_ms=30000,
        description="Pipeline total duration exceeded limit",
    ),
    "STORAGE_FULL": ErrorSpec(
        code="STORAGE_FULL", category=ErrorCategory.STORAGE,
        retryable=False, max_retries=0, base_delay_ms=0,
        description="Local storage quota exceeded",
    ),
    "PLAYWRIGHT_UNAVAILABLE": ErrorSpec(
        code="PLAYWRIGHT_UNAVAILABLE", category=ErrorCategory.SYSTEM,
        retryable=False, max_retries=0, base_delay_ms=0,
        description="Playwright not installed or browser launch failed",
    ),
    "NO_BINDING": ErrorSpec(
        code="NO_BINDING", category=ErrorCategory.SYSTEM,
        retryable=False, max_retries=0, base_delay_ms=0,
        description="Dataset has no source/pipeline binding",
    ),
    "NO_SOURCE": ErrorSpec(
        code="NO_SOURCE", category=ErrorCategory.SYSTEM,
        retryable=False, max_retries=0, base_delay_ms=0,
        description="Referenced source not found",
    ),
    "NO_PIPELINE": ErrorSpec(
        code="NO_PIPELINE", category=ErrorCategory.SYSTEM,
        retryable=False, max_retries=0, base_delay_ms=0,
        description="Referenced pipeline version not found",
    ),
    "NO_URL": ErrorSpec(
        code="NO_URL", category=ErrorCategory.SYSTEM,
        retryable=False, max_retries=0, base_delay_ms=0,
        description="Source config has no URL",
    ),
}


def get_error_spec(code: str) -> ErrorSpec:
    return ERROR_REGISTRY.get(code, ErrorSpec(
        code=code, category=ErrorCategory.SYSTEM,
        retryable=False, max_retries=0, base_delay_ms=0,
        description=f"Unknown error: {code}",
    ))


def classify_http_error(status_code: int) -> str:
    if status_code == 429:
        return "FETCH_HTTP_429"
    if 400 <= status_code < 500:
        return "FETCH_HTTP_4XX"
    if status_code >= 500:
        return "FETCH_HTTP_5XX"
    return "FETCH_CONNECTION_ERROR"


def compute_retry_delay_ms(spec: ErrorSpec, attempt: int) -> int:
    """Exponential backoff with jitter."""
    import random
    delay = spec.base_delay_ms * (2 ** attempt)
    jitter = random.randint(0, delay // 4)
    return min(delay + jitter, 300_000)  # cap at 5 minutes


class TraceAPIError(Exception):
    def __init__(self, code: str, detail: str = ""):
        self.code = code
        self.detail = detail
        self.spec = get_error_spec(code)
        super().__init__(f"[{code}] {detail or self.spec.description}")

    @property
    def retryable(self) -> bool:
        return self.spec.retryable
