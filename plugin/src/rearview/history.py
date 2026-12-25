"""Finds the request behind a correction and what the agent did with it."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from rearview.actions import ActionLog, log_from_moments
from rearview.detection.timeline import TOOL_KINDS, SessionTimeline
from rearview.storage.moments import Moment


@dataclass(frozen=True, slots=True)
class Mistake:
    """earlier holds what came before the request. log holds the agent's turns up to the
    correction, including an action the user refused."""

    request: Moment
    earlier: Sequence[Moment]
    log: ActionLog


def find_mistake(moments: Sequence[Moment], candidate_id: str) -> Mistake | None:
    """Return None if the session holds no request before the correction."""
    timeline = SessionTimeline(moments, ())
    anchor = next((i for i, m in enumerate(moments) if m.record_id == candidate_id), None)
    start = None if anchor is None else timeline.previous_human_prompt(anchor)
    if anchor is None or start is None:
        return None
    end = anchor + 1 if moments[anchor].kind in TOOL_KINDS else anchor
    return Mistake(moments[start], moments[:start], log_from_moments(moments[start + 1 : end]))


def human_turns(moments: Sequence[Moment]) -> Iterator[tuple[str, ActionLog]]:
    """Every request with what followed it, keyed by the record that ended the turn."""
    prompts = [i for i, moment in enumerate(moments) if moment.is_from_human]
    for start, end in zip(prompts, [*prompts[1:], len(moments)], strict=True):
        ended_by = moments[end].record_id if end < len(moments) else ""
        yield ended_by, log_from_moments(moments[start + 1 : end])
