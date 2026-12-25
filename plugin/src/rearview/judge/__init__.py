"""Asks a model which candidates are real corrections and what rule each one implies."""

from rearview.judge.prompt import (
    CATEGORIES,
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    VERDICT_SCHEMA,
    render_cases,
)
from rearview.judge.service import JudgeResult, judge, read_verdicts

__all__ = [
    "CATEGORIES",
    "PROMPT_VERSION",
    "SYSTEM_PROMPT",
    "VERDICT_SCHEMA",
    "JudgeResult",
    "judge",
    "read_verdicts",
    "render_cases",
]
