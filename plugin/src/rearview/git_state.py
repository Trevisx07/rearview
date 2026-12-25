"""Reads where a repository stood. Read-only, bounded in time, never takes git locks."""

import subprocess
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path

_GIT = ("git", "--no-optional-locks")
_STATUS = (*_GIT, "status", "--porcelain=v2", "--branch", "--untracked-files=no")
_LOG_TIMEOUT_S = 20


class GitPrecision(StrEnum):
    EXACT = "exact"  # read from the repository at that moment
    INFERRED = "inferred"  # last commit on the branch before that moment
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class GitState:
    """dirty covers tracked files only, because listing untracked files can be slow."""

    precision: GitPrecision
    commit: str | None = None
    branch: str | None = None
    dirty: bool | None = None


def read_git_state(folder: Path, timeout_s: float) -> GitState | None:
    """Return the current state, UNKNOWN if git is slow or missing, None outside a repository."""
    try:
        result = subprocess.run(
            _STATUS, cwd=folder, capture_output=True, text=True, timeout=timeout_s, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return GitState(GitPrecision.UNKNOWN)
    if result.returncode != 0:
        return None
    lines = result.stdout.splitlines()
    headers = dict(line[2:].split(" ", 1) for line in lines if line.startswith("# branch."))
    commit, branch = headers.get("branch.oid"), headers.get("branch.head")
    return GitState(
        GitPrecision.EXACT,
        commit=None if commit == "(initial)" else commit,
        branch=None if branch == "(detached)" else branch,
        dirty=any(not line.startswith("#") for line in lines),
    )


class BranchHistory:
    """The commits of one branch, for finding the one that was current at a given time."""

    def __init__(self, folder: Path, branch: str) -> None:
        self._times: list[int] = []
        self._commits: list[str] = []
        for line in reversed(_first_parent_log(folder, branch)):
            time, commit = line.split()
            self._times.append(int(time))
            self._commits.append(commit)

    def commit_at(self, timestamp: str) -> str | None:
        moment = datetime.fromisoformat(timestamp).timestamp()
        position = bisect_right(self._times, moment)
        return self._commits[position - 1] if position else None


def _first_parent_log(folder: Path, branch: str) -> Sequence[str]:
    # The full ref name keeps an odd branch name from being read as an option.
    command = (*_GIT, "log", "--first-parent", "--format=%ct %H", f"refs/heads/{branch}", "--")
    try:
        result = subprocess.run(
            command,
            cwd=folder,
            capture_output=True,
            text=True,
            timeout=_LOG_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    return result.stdout.splitlines() if result.returncode == 0 else []
