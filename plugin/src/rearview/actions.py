"""What an agent did, in one shape for stored sessions and for replays."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from rearview.detection.timeline import TOOL_KINDS, tool_input
from rearview.models import EventKind
from rearview.storage.moments import Moment

EDIT_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})


class Outcome(StrEnum):
    RAN = "ran"
    FAILED = "failed"
    DENIED = "denied"


_OUTCOMES = {
    EventKind.TOOL_SUCCEEDED: Outcome.RAN,
    EventKind.TOOL_FAILED: Outcome.FAILED,
    EventKind.TOOL_DENIED: Outcome.DENIED,
}


@dataclass(frozen=True, slots=True)
class Action:
    """One tool call. A denied call still shows what the agent wanted to do."""

    tool: str
    command: str = ""
    path: str = ""
    outcome: Outcome = Outcome.RAN
    content: str = ""  # what an edit wrote

    @property
    def edits(self) -> bool:
        return self.tool in EDIT_TOOLS

    def describe(self, limit: int = 160) -> str:
        target = " ".join((self.command or self.path).split())
        shown = target if len(target) <= limit else f"{target[: limit - 4]} ..."
        return f"{self.tool}{'' if self.outcome is Outcome.RAN else f' ({self.outcome})'}: {shown}"


@dataclass(frozen=True, slots=True)
class ActionLog:
    """finished means the agent ended its turn on its own and was not stopped."""

    actions: tuple[Action, ...]
    finished: bool
    final_text: str = ""


def action_from_tool(
    tool: str, values: Mapping[str, object], outcome: Outcome = Outcome.RAN
) -> Action:
    path = values.get("file_path") or values.get("notebook_path") or values.get("path") or ""
    return Action(tool, str(values.get("command") or ""), str(path), outcome, _written(values))


def _written(values: Mapping[str, object]) -> str:
    edits = values.get("edits")
    parts = [values, *(edits if isinstance(edits, list) else [])]
    texts = [
        part.get("content") or part.get("new_string") for part in parts if isinstance(part, Mapping)
    ]
    return "\n...\n".join(text for text in texts if isinstance(text, str))


def log_from_moments(moments: Sequence[Moment]) -> ActionLog:
    actions = []
    for moment in moments:
        if moment.kind not in TOOL_KINDS:
            continue
        tool = moment.tool_name or "Tool"
        action = action_from_tool(tool, tool_input(moment), _OUTCOMES[moment.kind])
        if tool == "Bash" and not action.command:
            # Long inputs are stored cut off and no longer parse. The raw text still helps.
            action = Action(tool, moment.fields.get("input", ""), "", action.outcome)
        actions.append(action)
    endings = [moment for moment in moments if moment.kind is EventKind.TURN_ENDED]
    return ActionLog(
        actions=tuple(actions),
        finished=bool(endings),
        final_text=endings[-1].fields.get("text", "") if endings else "",
    )
