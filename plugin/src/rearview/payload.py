"""Turns raw event content into redacted text fields of bounded size."""

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass

from rearview.config import MAX_PAYLOAD_BYTES
from rearview.jsontypes import JsonValue
from rearview.redact import redact_value

_BINARY = re.compile(r"[A-Za-z0-9+/=]{2000,}")


@dataclass(frozen=True, slots=True)
class Payload:
    """Text that is safe to store. Create it with build_payload only."""

    fields: Mapping[str, str]
    truncated: bool


def build_payload(raw: Mapping[str, JsonValue]) -> Payload:
    """Drop binaries, redact, then cap. Redacting first means a cut can never expose a secret."""
    texts: dict[str, str] = {}
    truncated = False
    for name, value in raw.items():
        if value is None:
            continue
        slim = _without_binaries(value)
        truncated = truncated or slim != value
        texts[name] = _to_text(redact_value(slim))
    capped = _cap(texts, MAX_PAYLOAD_BYTES)
    return Payload(fields=capped, truncated=truncated or capped != texts)


def fingerprint(value: JsonValue) -> str:
    """Identify a tool input across sources without revealing its content."""
    return hashlib.sha256(_to_text(redact_value(value)).encode()).hexdigest()[:32]


def _to_text(value: JsonValue) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _without_binaries(value: JsonValue) -> JsonValue:
    if isinstance(value, str):
        return _BINARY.sub(lambda match: f"[binary {len(match.group())} characters]", value)
    if isinstance(value, Mapping):
        return {key: _without_binaries(member) for key, member in value.items()}
    if isinstance(value, list):
        return [_without_binaries(item) for item in value]
    return value


def _cap(texts: Mapping[str, str], limit: int) -> dict[str, str]:
    """Share the limit fairly: short fields stay whole and long ones split what is left."""
    capped = dict(texts)
    remaining = limit
    by_size = sorted(texts, key=lambda name: len(texts[name].encode("utf-8", "replace")))
    for position, name in enumerate(by_size):
        allowance = remaining // (len(by_size) - position)
        capped[name] = _shorten(texts[name], allowance)
        remaining -= len(capped[name].encode())
    return capped


def _shorten(text: str, limit: int) -> str:
    # Lone surrogates are valid in JSON but not in UTF-8, so replace them here once.
    data = text.encode("utf-8", "replace")
    if len(data) <= limit:
        return data.decode()
    marker = f"\n[truncated {len(data) - limit} bytes]\n"
    keep = max(limit - len(marker) - 8, 0)
    # Errors and conclusions sit at the end of tool output, so keep both ends.
    tail = keep // 3
    head_text = data[: keep - tail].decode(errors="ignore")
    tail_text = data[len(data) - tail :].decode(errors="ignore")
    return head_text + marker + tail_text
