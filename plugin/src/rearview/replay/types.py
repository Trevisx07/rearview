"""The narrow interfaces between an experiment, its sandbox and the agent."""

from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from rearview.actions import ActionLog
from rearview.llm import LlmError, Usage


class Arm(StrEnum):
    WITHOUT = "without"
    WITH = "with"


class Stop(StrEnum):
    FINISHED = "finished"
    DECIDED = "decided"  # ended early because the grade was already certain
    LIMIT = "limit"  # out of turns, time or money
    FAILED = "failed"


class SandboxError(Exception):
    """The copy could not be made safely, so nothing was run."""


@dataclass(frozen=True, slots=True)
class Source:
    """Where a session stood. subfolder is the project's place in the repository."""

    repo: Path
    subfolder: str
    commit: str
    branch: str


@dataclass(frozen=True, slots=True)
class Workspace:
    """A disposable copy. The agent works in folder, which is root or lies inside it."""

    root: Path
    folder: Path
    loaded_log: Path
    rule_file: Path | None


class Sandbox(Protocol):
    def open(self, source: Source, rule: str | None) -> AbstractContextManager[Workspace]: ...


@dataclass(frozen=True, slots=True)
class AgentRun:
    """loaded lists the instruction files that Claude Code reported as loaded."""

    session_id: str
    model: str
    usage: Usage
    duration_ms: int
    log: ActionLog
    stop: Stop
    loaded: Sequence[Path] = ()
    error: LlmError | None = None


class Agent(Protocol):
    def run(
        self, workspace: Workspace, prompt: str, is_decided: Callable[[ActionLog], bool]
    ) -> AgentRun: ...
