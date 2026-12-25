"""Reads the result object that claude -p prints at the end of every run."""

import re

from rearview.jsontypes import JsonObject, get_object
from rearview.llm.types import ErrorKind, LlmError, RateLimitedError, Usage

_LIMIT_TEXT = re.compile(r"\b(?:usage|session|weekly|rate|hourly)[ -]limit", re.IGNORECASE)
_TOO_MANY_REQUESTS = 429
_SERVER_ERROR = 500


def read_usage(body: JsonObject) -> Usage:
    usage = get_object(body, "usage")
    return Usage(
        input_tokens=_count(usage, "input_tokens"),
        cache_creation_tokens=_count(usage, "cache_creation_input_tokens"),
        cache_read_tokens=_count(usage, "cache_read_input_tokens"),
        output_tokens=_count(usage, "output_tokens"),
        cost_usd=_number(body, "total_cost_usd"),
    )


def read_model(body: JsonObject) -> str | None:
    return next(iter(get_object(body, "modelUsage")), None)


def read_duration_ms(body: JsonObject) -> int:
    return _count(body, "duration_ms")


def find_api_error(body: JsonObject) -> LlmError | None:
    """Trust is_error, not subtype: an API error can still say success."""
    if body.get("is_error"):
        status = _count(body, "api_error_status")
        if status == _TOO_MANY_REQUESTS or _LIMIT_TEXT.search(str(body.get("result", ""))):
            return RateLimitedError()
        kind = ErrorKind.TRANSIENT if status >= _SERVER_ERROR else ErrorKind.PERMANENT
        return LlmError(kind, f"API error {status or 'without a status'}")
    return None


def _count(source: JsonObject, key: str) -> int:
    return int(_number(source, key))


def _number(source: JsonObject, key: str) -> float:
    value = source.get(key)
    return value if isinstance(value, int | float) else 0
