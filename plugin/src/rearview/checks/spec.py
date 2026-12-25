"""The check format. A model writes these, so everything is verified before use."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from rearview.jsontypes import JsonObject

_MAX_PATTERN_CHARS = 300
_MAX_PATTERNS = 12
# A repeated group that itself repeats can take exponential time.
_NESTED_REPEAT = re.compile(r"[+*}]\)*\)[+*{]")


class CheckKind(StrEnum):
    FORBIDDEN_COMMAND = "forbidden_command"
    REQUIRED_COMMAND = "required_command"
    FORBIDDEN_EDIT = "forbidden_edit"
    REQUIRED_ORDER = "required_order"


class CheckError(ValueError):
    """The check cannot be used. The message says why, so that a model can fix it."""


@dataclass(frozen=True, slots=True)
class Check:
    """patterns are regular expressions on shell commands, or path globs for FORBIDDEN_EDIT.

    REQUIRED_ORDER means that a command matching patterns must run after the last edit and
    before any command matching before. An empty before stands for finishing the task.
    only_after_edit limits a requirement to runs that changed a file.
    """

    kind: CheckKind
    patterns: tuple[str, ...]
    before: tuple[str, ...] = ()
    only_after_edit: bool = False


def parse_check(raw: Mapping[str, object]) -> Check:
    kind = raw.get("kind")
    if kind not in list(CheckKind):
        raise CheckError(f"unknown kind {kind!r}")
    kind = CheckKind(str(kind))
    patterns = _read_patterns(raw.get("patterns"), are_regular=kind is not CheckKind.FORBIDDEN_EDIT)
    if not patterns:
        raise CheckError("a check needs at least one pattern")
    return Check(
        kind=kind,
        patterns=patterns,
        before=_read_patterns(raw.get("before") or [], are_regular=True),
        only_after_edit=raw.get("only_after_edit") is True,
    )


def render_check(check: Check) -> JsonObject:
    return {
        "kind": check.kind.value,
        "patterns": list(check.patterns),
        "before": list(check.before),
        "only_after_edit": check.only_after_edit,
    }


def _read_patterns(raw: object, *, are_regular: bool) -> tuple[str, ...]:
    if not isinstance(raw, list) or len(raw) > _MAX_PATTERNS:
        raise CheckError(f"patterns must be a list of at most {_MAX_PATTERNS}")
    for pattern in raw:
        if not isinstance(pattern, str) or not 0 < len(pattern) <= _MAX_PATTERN_CHARS:
            raise CheckError(f"a pattern must be text of 1 to {_MAX_PATTERN_CHARS} characters")
        if are_regular:
            _verify_regular_expression(pattern)
    return tuple(raw)


def _verify_regular_expression(pattern: str) -> None:
    if _NESTED_REPEAT.search(pattern):
        raise CheckError(f"nested repetition is not allowed: {pattern}")
    try:
        re.compile(pattern)
    except re.error as error:
        raise CheckError(f"invalid regular expression {pattern}: {error}") from error
