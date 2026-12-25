"""The one event shape shared by live capture and backfill."""

from dataclasses import dataclass
from enum import StrEnum

from rearview.payload import Payload


class Source(StrEnum):
    HOOK = "hook"
    TRANSCRIPT = "transcript"


class EventKind(StrEnum):
    SESSION_STARTED = "session_started"
    USER_PROMPT = "user_prompt"
    TOOL_SUCCEEDED = "tool_succeeded"
    TOOL_FAILED = "tool_failed"
    TOOL_DENIED = "tool_denied"
    PERMISSION_REQUESTED = "permission_requested"
    INTERRUPTED = "interrupted"
    TURN_ENDED = "turn_ended"
    SESSION_ENDED = "session_ended"


class PromptOrigin(StrEnum):
    """Who wrote a prompt. Claude Code starts some turns itself."""

    HUMAN = "human"
    COMMAND = "command"
    AUTOMATED = "automated"
    UNKNOWN = "unknown"


class DeniedBy(StrEnum):
    USER = "user"
    UNATTENDED = "unattended"  # a prompt in a headless run, where nobody could answer
    AUTO_MODE = "auto_mode"
    RULE = "rule"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Event:
    """One thing that happened in a session.

    record_id identifies the exact source record, so the same record is never stored twice.
    moment_key identifies the real-world moment and is equal across sources, so a transcript
    row can replace the live row for the same moment.
    """

    record_id: str
    moment_key: str
    session_id: str
    kind: EventKind
    source: Source
    occurred_at: str
    project: str
    cwd: str
    payload: Payload
    prompt_id: str | None = None
    agent_id: str | None = None
    git_branch: str | None = None
    tool_name: str | None = None
    tool_use_id: str | None = None
    input_hash: str | None = None
    prompt_origin: PromptOrigin | None = None
    denied_by: DeniedBy | None = None


def prompt_moment(prompt_id: str) -> str:
    return f"prompt:{prompt_id}"


def tool_moment(tool_use_id: str) -> str:
    return f"tool:{tool_use_id}"


def interrupt_moment(prompt_id: str) -> str:
    return f"interrupt:{prompt_id}"


def turn_moment(prompt_id: str) -> str:
    return f"turn:{prompt_id}"


def record_moment(record_id: str) -> str:
    """For records that nothing in the other source can match."""
    return f"record:{record_id}"
