"""The gate for checks: catch the mistakes, leave ordinary work alone, memorise no names."""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from rearview.actions import ActionLog
from rearview.checks import Check, CheckError, Status, evaluate, parse_check
from rearview.jsontypes import JsonObject
from rearview.storage.rules import CheckAttempt

_MIN_CAUGHT = 2
_SHOWN_EXAMPLES = 5
_FILE_NAME = re.compile(
    r"[\w-]+\.(?:py|sh|js|mjs|ts|tsx|jsx|rb|go|rs|sql|ipynb|csv|json|xlsx|txt|md|ya?ml|toml|html"
    r"|css|pdf|docx)\b"
)
_OWN_SCRIPT = re.compile(r"[\w./-]+\.(?:py|sh|js|mjs|ts|rb)\b[^\n;&|]*")
_OPTION = re.compile(r"--[a-z][\w-]*")
# Names that mean the same in every project.
_COMMON_FILES = frozenset(
    {
        *("package.json", "package-lock.json", "tsconfig.json", "pyproject.toml", "Cargo.toml"),
        *("requirements.txt", "README.md", "CLAUDE.md", "AGENTS.md", "CHANGELOG.md", "manage.py"),
        *("setup.py", "conftest.py", "docker-compose.yml", "docker-compose.yaml"),
    }
)


@dataclass(frozen=True, slots=True)
class Gate:
    """min_caught is the share of original mistakes a check must flag, and at least two.
    max_false_flags is the share of ordinary turns it may flag."""

    min_caught: float
    max_false_flags: float


@dataclass(frozen=True, slots=True)
class Trial:
    """An attempt and, for a second try, what the check got wrong."""

    attempt: CheckAttempt
    feedback: str


def try_check(
    spec: JsonObject,
    mistakes: Sequence[ActionLog],
    others: Sequence[ActionLog],
    projects: Sequence[str],
    gate: Gate,
) -> Trial:
    try:
        check = parse_check(spec)
    except CheckError as error:
        return Trial(CheckAttempt(spec, cases=len(mistakes), problem=str(error)), str(error))
    missed = [log for log in mistakes if not _flags(check, log)]
    alarms = [log for log in others if _flags(check, log)]
    caught = len(mistakes) - len(missed)

    problems = []
    names = find_memorised_names(check, mistakes, projects)
    if names:
        problems.append(f"it names things from one project: {', '.join(names)}")
    if caught < max(_MIN_CAUGHT, gate.min_caught * len(mistakes)):
        problems.append(f"it flags only {caught} of the {len(mistakes)} original mistakes")
    if len(alarms) > gate.max_false_flags * len(others):
        problems.append(f"it also flags {len(alarms)} of {len(others)} ordinary turns")
    problem = ", ".join(problems)
    attempt = CheckAttempt(spec, caught, len(mistakes), len(alarms), len(others), problem)
    examples = _describe("Missed mistakes", missed) + _describe("Ordinary turns flagged", alarms)
    return Trial(attempt, f"{problem}{examples}")


def find_memorised_names(
    check: Check, mistakes: Sequence[ActionLog], projects: Sequence[str]
) -> Sequence[str]:
    """File names, project folders and options of own scripts, which mean nothing elsewhere."""
    commands = "\n".join(action.command for log in mistakes for action in log.actions)
    options = {option for run in _OWN_SCRIPT.findall(commands) for option in _OPTION.findall(run)}
    folders = {part for project in projects for part in project.split("/")[3:]}
    found: dict[str, None] = {}
    for pattern in (*check.patterns, *check.before):
        plain = re.sub(r"\\([./_-])", r"\1", pattern)
        words = set(re.findall(r"[\w-]+", plain))
        names = [name for name in _FILE_NAME.findall(plain) if name not in _COMMON_FILES]
        names += sorted(folders & words)
        names += [option for option in sorted(options) if "--" in plain and option[2:] in words]
        found |= dict.fromkeys(names)
    return list(found)


def _flags(check: Check, log: ActionLog) -> bool:
    return evaluate(check, log).status is Status.VIOLATED


def _describe(title: str, logs: Sequence[ActionLog]) -> str:
    lines = [
        " | ".join(action.describe(100) for action in log.actions[-4:]) or "(no tool calls)"
        for log in logs[:_SHOWN_EXAMPLES]
    ]
    return f"\n{title}:\n" + "\n".join(f"  - {line}" for line in lines) if lines else ""
