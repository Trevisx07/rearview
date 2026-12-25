"""Turns a past correction into a situation that can be repeated, or says why it cannot."""

import re
from collections.abc import Sequence, Set
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path

from rearview.actions import Action, ActionLog, log_from_moments
from rearview.checks import Check, Status, evaluate
from rearview.git_state import GitPrecision, GitState
from rearview.history import Mistake, find_mistake
from rearview.replay.git import GitError, git
from rearview.replay.types import Source
from rearview.storage.moments import Moment
from rearview.storage.rules import ClusterCase

PROMPT_VERSION = "replay-1"

_MAX_EARLIER_REQUESTS = 3
_MAX_REQUEST_CHARS = 300
_MAX_FILES = 15
_REPLAY_TOOLS = frozenset({"Bash", "Read", "Edit", "MultiEdit", "Write", "Glob", "Grep"})
# Tools that only organise the work. Their absence does not change what can be known.
_HARMLESS_TOOLS = frozenset({"TodoWrite", "TaskCreate", "TaskUpdate", "TaskList", "ToolSearch"})
_NETWORK = re.compile(
    r"(?:^|[\s;&|(])(?:curl|wget|ssh|scp|rsync|aws|az|azcopy|gcloud|gsutil|gh|docker|kubectl"
    r"|psql|mysql|redis-cli|vercel|railway|supabase|git\s+(?:push|pull|fetch|clone))\s"
)
_ABSOLUTE_PATH = re.compile(r"(?:^|[\s\"'=(<>])((?:/|~/)[\w.@~+-][^\s\"';|&<>()]*)")
_SYSTEM_FOLDERS = ("/dev/", "/usr/", "/bin/", "/etc/", "/proc/")
_INCOMPLETE = re.compile(r"\[truncated \d+ bytes\]|\[(?:image|document)\]")


_NO_STATE = GitState(GitPrecision.UNKNOWN)


class Problem(StrEnum):
    NO_REQUEST = "no request before the correction"
    REQUEST_CUT = "the request is incomplete or had an image"
    NOT_FLAGGED = "the check does not flag the original mistake"
    EXTERNAL = "needed the network or an external tool"
    OUTSIDE = "worked on files outside the project"
    FOLDER_MISSING = "the project folder is gone"
    NOT_A_REPOSITORY = "not a git repository"
    PARTIAL_CLONE = "a partial clone, which git would change when reading it"
    COMMIT_UNKNOWN = "the commit is unknown"
    COMMIT_GONE = "the commit is no longer in the repository"
    NOT_TRACKED = "the project's files were not in git"


@dataclass(frozen=True, slots=True)
class ReplayCase:
    """has_lost_changes means that uncommitted work existed, which the copy does not have."""

    candidate_id: str
    prompt: str = ""
    source: Source | None = None
    precision: GitPrecision = GitPrecision.UNKNOWN
    has_lost_changes: bool = False
    problem: Problem | None = None


def assess(
    case: ClusterCase,
    moments: Sequence[Moment],
    state: GitState | None,
    check: Check | None,
    possible_corrections: Set[str],
) -> ReplayCase:
    state = state or _NO_STATE
    result = ReplayCase(case.candidate_id, precision=state.precision)
    mistake = find_mistake(moments, case.candidate_id)
    if mistake is None:
        return replace(result, problem=Problem.NO_REQUEST)
    project = Path(case.project)
    result = replace(
        result,
        prompt=_render_prompt(mistake, project, possible_corrections),
        has_lost_changes=bool(state.dirty or _edited(mistake.earlier)),
    )
    # The repository comes first, because that is the reason the user can do something about.
    located = _locate(project, state)
    if isinstance(located, Problem):
        return replace(result, problem=located)
    return replace(result, source=located, problem=_find_history_problem(mistake, project, check))


def _render_prompt(mistake: Mistake, project: Path, possible_corrections: Set[str]) -> str:
    """The request, after a neutral account of what came before it.

    Earlier messages that may be corrections are left out: they could state the rule.
    """
    request = mistake.request.fields.get("text", "")
    requests = [
        " ".join(moment.fields.get("text", "").split())[:_MAX_REQUEST_CHARS]
        for moment in mistake.earlier
        if moment.is_from_human and moment.record_id not in possible_corrections
    ]
    parts = []
    if requests:
        lines = "\n".join(f"- {text}" for text in requests[-_MAX_EARLIER_REQUESTS:])
        parts.append(f"Earlier in this session I asked for:\n{lines}")
    files = [_shorten(path, project) for path in _edited(mistake.earlier)]
    if files:
        parts.append(f"Files changed so far: {', '.join(files[:_MAX_FILES])}")
    return "\n\n".join([*parts, f"Now: {request}" if parts else request])


def _edited(moments: Sequence[Moment]) -> list[str]:
    actions = log_from_moments(moments).actions
    return list(dict.fromkeys(action.path for action in actions if action.edits and action.path))


def _shorten(path: str, project: Path) -> str:
    try:
        return str(Path(path).relative_to(project))
    except ValueError:
        return Path(path).name


def _find_history_problem(mistake: Mistake, project: Path, check: Check | None) -> Problem | None:
    if _INCOMPLETE.search(mistake.request.fields.get("text", "")):
        return Problem.REQUEST_CUT
    before = mistake.log.actions
    if check is not None:
        position = _first_violation(check, mistake.log)
        if position is None:
            return Problem.NOT_FLAGGED
        before = before[:position]
    if any(_is_external(action) for action in before):
        return Problem.EXTERNAL
    if any(_leaves(action, project) for action in before):
        return Problem.OUTSIDE
    return None


def _first_violation(check: Check, log: ActionLog) -> int | None:
    """Position of the action that broke the rule. The end counts for something left undone."""
    for count in range(1, len(log.actions) + 1):
        part = ActionLog(log.actions[:count], finished=False)
        if evaluate(check, part).status is Status.VIOLATED:
            return count - 1
    is_violated = evaluate(check, log).status is Status.VIOLATED
    return len(log.actions) if is_violated else None


def _is_external(action: Action) -> bool:
    known = action.tool in _REPLAY_TOOLS or action.tool in _HARMLESS_TOOLS
    return not known or bool(_NETWORK.search(f"{action.command} "))


def _leaves(action: Action, project: Path) -> bool:
    found = _ABSOLUTE_PATH.findall(action.command)
    if action.path.startswith(("/", "~")):
        found.append(action.path)
    return any(
        not path.startswith(_SYSTEM_FOLDERS) and not Path(path).expanduser().is_relative_to(project)
        for path in found
    )


def _locate(project: Path, state: GitState) -> Source | Problem:
    if not project.is_dir():
        return Problem.FOLDER_MISSING
    try:
        root = Path(git(project, "rev-parse", "--show-toplevel").rstrip("\n"))
    except GitError:
        return Problem.NOT_A_REPOSITORY
    if state.commit is None:
        return Problem.COMMIT_UNKNOWN
    if ".promisor" in git(root, "config", "--local", "--list", "--name-only"):
        return Problem.PARTIAL_CLONE
    subfolder = project.resolve().relative_to(root.resolve()).as_posix()
    subfolder = "" if subfolder == "." else subfolder
    return _find_commit(Source(root, subfolder, state.commit, state.branch or "main"))


def _find_commit(source: Source) -> Source | Problem:
    folder = f"{source.subfolder or '.'}/"
    try:
        tree = git(source.repo, "ls-tree", "--name-only", source.commit, "--", folder)
    except GitError:
        return Problem.COMMIT_GONE
    return source if tree else Problem.NOT_TRACKED
