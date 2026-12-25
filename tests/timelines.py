"""Builds synthetic session timelines for detection tests."""

import json
from typing import Any

from rearview.models import DeniedBy, EventKind, PromptOrigin
from rearview.storage.moments import Moment, ProjectPrompt


class TimelineBuilder:
    def __init__(self) -> None:
        self.moments: list[Moment] = []

    def _add(self, kind: EventKind, fields: dict[str, str], **extra: Any) -> "TimelineBuilder":
        number = len(self.moments)
        self.moments.append(
            Moment(
                record_id=f"m{number}",
                kind=kind,
                occurred_at=f"2026-12-01T10:{number:02}:00.000Z",
                fields=fields,
                **extra,
            )
        )
        return self

    def user(self, text: str, origin: PromptOrigin = PromptOrigin.HUMAN) -> "TimelineBuilder":
        return self._add(EventKind.USER_PROMPT, {"text": text}, prompt_origin=origin)

    def tool(
        self, name: str, kind: EventKind = EventKind.TOOL_SUCCEEDED, **tool_input: str
    ) -> "TimelineBuilder":
        return self._add(kind, {"input": json.dumps(tool_input), "output": "x"}, tool_name=name)

    def denied(
        self, by: DeniedBy = DeniedBy.USER, feedback: str | None = None, **tool_input: str
    ) -> "TimelineBuilder":
        fields = {"input": json.dumps(tool_input or {"command": "npm install"})}
        if feedback:
            fields["feedback"] = feedback
        return self._add(EventKind.TOOL_DENIED, fields, tool_name="Bash", denied_by=by)

    def interrupt(self) -> "TimelineBuilder":
        return self._add(EventKind.INTERRUPTED, {"text": "[Request interrupted by user]"})

    def answer(self, text: str = "Done.") -> "TimelineBuilder":
        return self._add(EventKind.TURN_ENDED, {"text": text})

    @property
    def prompts(self) -> list[ProjectPrompt]:
        return [
            ProjectPrompt(moment.occurred_at, moment.fields["text"])
            for moment in self.moments
            if moment.kind is EventKind.USER_PROMPT
        ]
