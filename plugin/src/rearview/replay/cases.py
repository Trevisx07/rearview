"""Turns a past correction into a situation that can be repeated, or says why it cannot."""

import re
from collections.abc import Callable, Mapping, Sequence, Set
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path

from rearview.actions import Action, ActionLog, log_from_moments
from rearview.checks import Check, Status, evaluate
from rearview.git_state import GitPrecision, GitState
from rearview.history import Mistake, find_mistake
from rearview.replay.git import GitError, git
from rearview.replay.types import FileSource, GitSource, Level, Source
from rearview.storage.moments import Moment
from rearview.storage.rules import ClusterCase

PROMPT_VERSION = "replay-2"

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


_PARTIAL_FOLDER = (
    "This folder holds only part of the project. Files that are missing here do exist in the "
    "real one."
)
_NO_STATE = GitState(GitPrecision.UNKNOWN)


class Problem(StrEnum):
    NO_REQUEST = "no request before the correction"
    REQUEST_CUT = "the request is incomplete or had an image"
    NOT_FLAGGED = "the check does not flag the original mistake"
    NEEDS_FILES = "needs project files that cannot be restored"
    UNDECIDED = "a model has not yet decided whether it needs files"


class Caveat(StrEnum):
    """What a replay cannot repeat. The case still counts, and the caveat is shown."""

    EXTERNAL = "the original used the network or an external tool"
    OUTSIDE = "the original used files outside the project"
    LOST_CHANGES = "uncommitted changes are missing"


class NoCommit(StrEnum):
    """Why level A is not available."""

    FOLDER_MISSING = "the project folder is gone"
    NOT_A_REPOSITORY = "not a git repository"
    PARTIAL_CLONE = "a partial clone, which git would change when reading it"
    COMMIT_UNKNOWN = "the commit is unknown"
    COMMIT_GONE = "the commit is no longer in the repository"
    NOT_TRACKED = "the project's files were not in git"


@dataclass(frozen=True, slots=True)
class ReplayCase:
    """level and source are set exactly if there is no problem."""

    candidate_id: str
    prompt: str = ""
    level: Level | None = None
    source: Source | None = None
    precision: GitPrecision = GitPrecision.UNKNOWN
    caveats: tuple[str, ...] = ()
    problem: Problem | None = None

    @property
    def rebuilt_files(self) -> int:
        return len(self.source.files) if isinstance(self.source, FileSource) else 0


@dataclass(frozen=True, slots=True)
class Evidence:
    """What is known about one case. needs_files is None until a model has decided."""

    moments: Sequence[Moment]
    state: GitState | None
    possible_corrections: Set[str]
    rebuild: Callable[[], Mapping[str, str]]
    needs_files: bool | None = None


def assess(case: ClusterCase, evidence: Evidence, check: Check | None) -> ReplayCase:
    """Pick the highest level the case can be replayed at."""
    result = ReplayCase(case.candidate_id)
    mistake = find_mistake(evidence.moments, case.candidate_id)
    if mistake is None:
        return replace(result, problem=Problem.NO_REQUEST)
    if _INCOMPLETE.search(mistake.request.fields.get("text", "")):
        return replace(result, problem=Problem.REQUEST_CUT)
    before = _actions_before_mistake(mistake.log, check)
    if before is None:
        return replace(result, problem=Problem.NOT_FLAGGED)

    project = Path(case.project)
    prompt = _render_prompt(mistake, project, evidence.possible_corrections)
    caveats = _find_caveats(before, project)
    state = evidence.state or _NO_STATE
    commit = _locate(project, state)
    if isinstance(commit, GitSource):
        if state.dirty or _edited(mistake.earlier):
            caveats += (Caveat.LOST_CHANGES,)
        return ReplayCase(case.candidate_id, prompt, Level.COMMIT, commit, state.precision, caveats)
    prompt = f"{_PARTIAL_FOLDER}\n\n{prompt}"
    return _use_files(
        replace(result, prompt=prompt, caveats=(commit, *caveats)), project.name, evidence
    )


def _use_files(case: ReplayCase, name: str, evidence: Evidence) -> ReplayCase:
    """Without a commit, rebuild files. Without files, only some requests make sense."""
    files = evidence.rebuild()
    if files:
        return replace(case, level=Level.REBUILT, source=FileSource(name, files))
    if evidence.needs_files is None:
        return replace(case, problem=Problem.UNDECIDED)
    if evidence.needs_files:
        return replace(case, problem=Problem.NEEDS_FILES)
    return replace(case, level=Level.REQUEST, source=FileSource(name, {}))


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
    text = "\n\n".join([*parts, f"Now: {request}" if parts else request])
    # The copy lives elsewhere, and the agent must not go looking for the original.
    return text.replace(str(project), ".")


def _edited(moments: Sequence[Moment]) -> list[str]:
    actions = log_from_moments(moments).actions
    return list(dict.fromkeys(action.path for action in actions if action.edits and action.path))


def _shorten(path: str, project: Path) -> str:
    try:
        return str(Path(path).relative_to(project))
    except ValueError:
        return Path(path).name


def _actions_before_mistake(log: ActionLog, check: Check | None) -> Sequence[Action] | None:
    """All actions if no check can tell. None if the check does not see the mistake."""
    if check is None:
        return log.actions
    position = _first_violation(check, log)
    return None if position is None else log.actions[:position]


def _find_caveats(actions: Sequence[Action], project: Path) -> tuple[str, ...]:
    found = (
        (Caveat.EXTERNAL, any(_is_external(action) for action in actions)),
        (Caveat.OUTSIDE, any(_leaves(action, project) for action in actions)),
    )
    return tuple(caveat for caveat, applies in found if applies)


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


def _locate(project: Path, state: GitState) -> GitSource | NoCommit:
    if not project.is_dir():
        return NoCommit.FOLDER_MISSING
    try:
        root = Path(git(project, "rev-parse", "--show-toplevel").rstrip("\n"))
    except GitError:
        return NoCommit.NOT_A_REPOSITORY
    if state.commit is None:
        return NoCommit.COMMIT_UNKNOWN
    if ".promisor" in git(root, "config", "--local", "--list", "--name-only"):
        return NoCommit.PARTIAL_CLONE
    subfolder = project.resolve().relative_to(root.resolve()).as_posix()
    subfolder = "" if subfolder == "." else subfolder
    return _find_commit(GitSource(root, subfolder, state.commit, state.branch or "main"))


def _find_commit(source: GitSource) -> GitSource | NoCommit:
    folder = f"{source.subfolder or '.'}/"
    try:
        tree = git(source.repo, "ls-tree", "--name-only", source.commit, "--", folder)
    except GitError:
        return NoCommit.COMMIT_GONE
    return source if tree else NoCommit.NOT_TRACKED
