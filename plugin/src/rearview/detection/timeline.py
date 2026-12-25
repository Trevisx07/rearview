"""A session in order, with the lookups that heuristics and windows share."""

import json
from collections.abc import Iterator, Mapping, Sequence

from rearview.models import EventKind
from rearview.storage.moments import Moment, ProjectPrompt

TOOL_KINDS = (EventKind.TOOL_SUCCEEDED, EventKind.TOOL_FAILED, EventKind.TOOL_DENIED)


class SessionTimeline:
    def __init__(self, moments: Sequence[Moment], project_prompts: Sequence[ProjectPrompt]) -> None:
        self.moments = moments
        self.project_prompts = project_prompts

    def human_prompts(self) -> Iterator[int]:
        return (index for index, moment in enumerate(self.moments) if moment.is_from_human)

    def previous_prompt(self, index: int) -> int | None:
        """The last prompt before index, whoever wrote it."""
        for earlier in range(index - 1, -1, -1):
            if self.moments[earlier].kind is EventKind.USER_PROMPT:
                return earlier
        return None

    def previous_human_prompt(self, index: int) -> int | None:
        for earlier in range(index - 1, -1, -1):
            if self.moments[earlier].is_from_human:
                return earlier
        return None

    def turn_before(self, index: int) -> Sequence[Moment]:
        """What happened between the previous prompt and index."""
        start = self.previous_prompt(index)
        return self.moments[0 if start is None else start + 1 : index]

    def correction_anchor(self, index: int) -> int:
        """Where the user said what was wrong with the action they stopped at index.

        That is the message right after the stop if there is one. Otherwise it is the first
        of the stops in a row, so that a denial and its interrupt count as one moment.
        """
        if self.moments[index].fields.get("feedback"):
            return index
        for later in range(index + 1, len(self.moments)):
            moment = self.moments[later]
            if moment.is_from_human:
                return later
            if moment.kind is not EventKind.INTERRUPTED and moment.kind not in TOOL_KINDS:
                break
        while index > 0 and self.moments[index - 1].is_human_stop:
            index -= 1
        return index


def tool_input(moment: Moment) -> Mapping[str, object]:
    """Parse a stored tool input. Capped inputs are no longer valid JSON and yield nothing."""
    try:
        parsed = json.loads(moment.fields.get("input", ""))
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}
