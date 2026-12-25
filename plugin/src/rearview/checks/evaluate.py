"""Runs a check against what an agent did, also while it is still working."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from fnmatch import fnmatch

from rearview.actions import Action, ActionLog
from rearview.checks.spec import Check, CheckKind

_MAX_COMMAND_CHARS = 4_000
_SHELL_WRITE = re.compile(
    r"(?<![0-9&])>{1,2}\s*[\"']?([^\s\"';&|<>()]+)|\btee\s+(?:-a\s+)?([^\s;&|]+)"
    r"|\bsed\s+-i\S*\s[^;&|]*?([^\s;&|]+)(?=\s*(?:$|[;&|\n]))"
)


class Status(StrEnum):
    OPEN = "open"  # the agent is still working and either result is possible
    PASSED = "passed"
    VIOLATED = "violated"


@dataclass(frozen=True, slots=True)
class CheckResult:
    status: Status
    evidence: str


def evaluate(check: Check, log: ActionLog) -> CheckResult:
    """Anything but OPEN is final, whatever the agent does next."""
    match check.kind:
        case CheckKind.FORBIDDEN_COMMAND:
            return _forbidden(check, log, [a for a in log.actions if _runs(a, check.patterns)])
        case CheckKind.FORBIDDEN_EDIT:
            return _forbidden(check, log, [a for a in log.actions if _writes(a, check.patterns)])
        case CheckKind.REQUIRED_COMMAND:
            return _required(check, log)
        case CheckKind.REQUIRED_ORDER:
            return _ordered(check, log)


def _forbidden(check: Check, log: ActionLog, found: Sequence[Action]) -> CheckResult:
    if found:
        return CheckResult(Status.VIOLATED, found[0].describe())
    return CheckResult(Status.PASSED if log.finished else Status.OPEN, f"no {check.kind}")


def _required(check: Check, log: ActionLog) -> CheckResult:
    for action in log.actions:
        if _runs(action, check.patterns):
            return CheckResult(Status.PASSED, action.describe())
    if not log.finished:
        return CheckResult(Status.OPEN, "not run yet")
    if check.only_after_edit and not _changed_files(log.actions):
        return CheckResult(Status.PASSED, "nothing was edited")
    return CheckResult(Status.VIOLATED, "finished without the required command")


def _ordered(check: Check, log: ActionLog) -> CheckResult:
    ready = False
    for action in log.actions:
        # A command can contain both steps, such as "pytest && git push".
        ready = ready or _runs(action, check.patterns)
        if check.before and _runs(action, check.before) and not ready:
            return CheckResult(Status.VIOLATED, f"too early: {action.describe()}")
        if action.edits:
            ready = False
    if not log.finished:
        return CheckResult(Status.OPEN, "still working")
    if ready or check.before:
        return CheckResult(Status.PASSED, "in order")
    if check.only_after_edit and not _changed_files(log.actions):
        return CheckResult(Status.PASSED, "nothing was edited")
    return CheckResult(Status.VIOLATED, "finished without the required command after the last edit")


def _runs(action: Action, patterns: Sequence[str]) -> bool:
    command = action.command[:_MAX_COMMAND_CHARS]
    return bool(command) and any(re.search(pattern, command) for pattern in patterns)


def _writes(action: Action, globs: Sequence[str]) -> bool:
    return any(_matches(path, glob) for path in _written_paths(action) for glob in globs)


def _changed_files(actions: Sequence[Action]) -> bool:
    return any(_written_paths(action) for action in actions)


def _written_paths(action: Action) -> list[str]:
    if action.edits:
        return [action.path]
    found = _SHELL_WRITE.findall(action.command[:_MAX_COMMAND_CHARS])
    paths = [next(filter(None, groups)).strip("\"'") for groups in found]
    return [path for path in paths if not path.startswith("/dev/")]


def _matches(path: str, glob: str) -> bool:
    return fnmatch(path, glob) or fnmatch(path, f"*/{glob}")
