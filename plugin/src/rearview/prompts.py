"""Decides who wrote a prompt."""

import re

from rearview.models import PromptOrigin

_AUTOMATED = re.compile(
    r"\s*<(?:task-notification|cross-session-message|teammate-message|system-reminder)\b"
)
# A slash command has no second slash, which tells it apart from a file path.
_COMMAND = re.compile(r"\s*(?:<command-(?:name|message)>|/[A-Za-z0-9][\w:-]*(?:\s|$))")


def classify_prompt(text: str, declared_origin: str | None = None) -> PromptOrigin:
    """Use the origin Claude Code recorded if there is one, else the shape of the text.

    Hooks receive no origin, so a live prompt that looks human stays UNKNOWN until the
    transcript confirms it.
    """
    if _COMMAND.match(text):
        return PromptOrigin.COMMAND
    if declared_origin == "human":
        return PromptOrigin.HUMAN
    if declared_origin is not None or _AUTOMATED.match(text):
        return PromptOrigin.AUTOMATED
    return PromptOrigin.UNKNOWN
