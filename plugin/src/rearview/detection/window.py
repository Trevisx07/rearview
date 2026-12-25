"""Builds the short text about one candidate that the judge and the labeller read."""

from collections.abc import Sequence

from rearview.detection.timeline import TOOL_KINDS, SessionTimeline, tool_input
from rearview.models import DeniedBy, EventKind
from rearview.redact import redact_text
from rearview.storage.moments import Moment

# About 1,500 tokens at four characters per token.
MAX_WINDOW_CHARS = 6_000

_REQUEST_CHARS = 1_000
_CORRECTION_CHARS = 1_600
_ANSWER_CHARS = 500
_FOLLOW_UP_CHARS = 250
_ACTION_CHARS = 140
_EDIT_CHARS = 80
_ACTIONS_BEFORE = 10
_ACTIONS_AFTER = 4

_TARGET_KEYS = ("command", "file_path", "path", "pattern", "url", "query", "description", "prompt")


def build_window(session: SessionTimeline, anchor: int) -> str:
    moments = session.moments
    request_at = session.previous_prompt(anchor)
    request = "[none]" if request_at is None else _clip(_text(moments[request_at]), _REQUEST_CHARS)
    before = _describe(session.turn_before(anchor), _ACTIONS_BEFORE, keep_last=True)
    after = _describe_next(moments[anchor + 1 :])
    # The parts are redacted already, but joining lines can bring a secret into view.
    window = "\n\n".join(
        (
            f"REQUEST\n{request}",
            f"AGENT DID\n{before or '[nothing yet]'}",
            f"USER THEN\n{_correction(moments[anchor])}",
            f"WHAT HAPPENED NEXT\n{after or '[nothing recorded]'}",
        )
    )
    return redact_text(window)


def _correction(moment: Moment) -> str:
    if moment.kind is EventKind.INTERRUPTED:
        return "[interrupted the agent without a message]"
    if moment.kind is EventKind.TOOL_DENIED:
        feedback = moment.fields.get("feedback", "[no message]")
        return f"{_action(moment)}\n{_clip(feedback, _CORRECTION_CHARS)}"
    return _clip(_text(moment), _CORRECTION_CHARS)


def _describe_next(later: Sequence[Moment]) -> str:
    end = next(
        (at for at, moment in enumerate(later) if moment.kind is EventKind.USER_PROMPT), len(later)
    )
    lines = [_describe(later[:end], _ACTIONS_AFTER, keep_last=False)]
    if end < len(later) and later[end].is_from_human:
        lines.append(f"User said: {_clip(_text(later[end]), _FOLLOW_UP_CHARS)}")
    return "\n".join(line for line in lines if line)


def _describe(moments: Sequence[Moment], limit: int, *, keep_last: bool) -> str:
    actions = [
        "- [user interrupted]" if moment.kind is EventKind.INTERRUPTED else f"- {_action(moment)}"
        for moment in moments
        if moment.kind in TOOL_KINDS or moment.kind is EventKind.INTERRUPTED
    ]
    hidden = len(actions) - limit
    if hidden > 0 and keep_last:
        actions = [f"- [{hidden} earlier actions]", *actions[-limit:]]
    elif hidden > 0:
        actions = [*actions[:limit], f"- [{hidden} more actions]"]
    answers = [moment for moment in moments if moment.kind is EventKind.TURN_ENDED]
    if answers:
        actions.append(f"Agent said: {_clip(_text(answers[-1]), _ANSWER_CHARS)}")
    return "\n".join(actions)


def _action(moment: Moment) -> str:
    outcome = ""
    if moment.kind is EventKind.TOOL_FAILED:
        outcome = " (failed)"
    elif moment.kind is EventKind.TOOL_DENIED:
        outcome = " (denied by the user)" if moment.denied_by is DeniedBy.USER else " (blocked)"
    values = tool_input(moment)
    target = next((str(values[key]) for key in _TARGET_KEYS if values.get(key)), None)
    if target is None:
        target = moment.fields.get("input", "")
    line = f"{moment.tool_name or 'Tool'}{outcome}: {_clip(_one_line(target), _ACTION_CHARS)}"
    new_text = values.get("new_string") or values.get("content")
    if new_text:
        line += f", new text: {_clip(_one_line(str(new_text)), _EDIT_CHARS)}"
    return line


def _text(moment: Moment) -> str:
    return moment.fields.get("text", "").strip()


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[: limit - 4].rstrip()} ..."
