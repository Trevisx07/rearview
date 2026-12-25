"""Searches new and changed sessions with every heuristic."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

from rearview.clock import minutes_before
from rearview.config import ACTIVE_SESSION_MINUTES
from rearview.detection.heuristics import Heuristic
from rearview.detection.timeline import SessionTimeline
from rearview.detection.window import build_window
from rearview.storage.candidates import Candidate, CandidateRepository
from rearview.storage.redaction import window_hash


@dataclass(slots=True)
class DetectionResult:
    sessions: int = 0
    active_sessions: int = 0
    candidates: int = 0
    by_heuristic: Counter[str] = field(default_factory=Counter)


def detect(
    repository: CandidateRepository, heuristics: Sequence[Heuristic], now: str
) -> DetectionResult:
    result = DetectionResult()
    signature = ",".join(f"{heuristic.id}@{heuristic.version}" for heuristic in heuristics)
    searched = repository.searched()
    idle_since = minutes_before(now, ACTIVE_SESSION_MINUTES)
    for session in repository.sessions():
        fingerprint = f"{session.fingerprint} {signature}"
        if searched.get(session.session_id) == fingerprint:
            continue
        # The window includes what happened next, so wait until there is a next.
        if session.last_event_at > idle_since:
            result.active_sessions += 1
            continue
        timeline = SessionTimeline(
            repository.moments(session.session_id), repository.prompts(session.project)
        )
        candidates = _find_candidates(timeline, heuristics)
        repository.replace(session.session_id, candidates, fingerprint)
        result.sessions += 1
        result.candidates += len(candidates)
        for candidate in candidates:
            result.by_heuristic.update(candidate.signals.keys())
    return result


def _find_candidates(
    timeline: SessionTimeline, heuristics: Sequence[Heuristic]
) -> Sequence[Candidate]:
    signals: dict[int, dict[str, int]] = {}
    for heuristic in heuristics:
        for anchor in heuristic.find(timeline):
            signals.setdefault(anchor, {})[heuristic.id] = heuristic.version
    candidates = []
    for anchor, fired in sorted(signals.items()):
        moment = timeline.moments[anchor]
        window = build_window(timeline, anchor)
        candidates.append(
            Candidate(
                candidate_id=moment.record_id,
                occurred_at=moment.occurred_at,
                window=window,
                window_hash=window_hash(window),
                signals=fired,
            )
        )
    return candidates


def rebuild_windows(repository: CandidateRepository, session_id: str) -> dict[str, str]:
    """Build the windows of a session again from its stored events, by candidate id."""
    timeline = SessionTimeline(repository.moments(session_id), ())
    return {
        moment.record_id: build_window(timeline, position)
        for position, moment in enumerate(timeline.moments)
    }
