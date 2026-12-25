"""Stores possible corrections and remembers which sessions were searched."""

import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from rearview.storage.connection import transaction
from rearview.storage.moments import (
    Moment,
    ProjectPrompt,
    SessionState,
    project_prompts,
    session_moments,
    session_states,
)


@dataclass(frozen=True, slots=True)
class Candidate:
    """signals maps the id of each heuristic that fired to its version."""

    candidate_id: str
    occurred_at: str
    window: str
    window_hash: str
    signals: Mapping[str, int]


class CandidateRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def sessions(self) -> Sequence[SessionState]:
        return session_states(self._conn)

    def moments(self, session_id: str) -> Sequence[Moment]:
        return session_moments(self._conn, session_id)

    def prompts(self, project: str) -> Sequence[ProjectPrompt]:
        return project_prompts(self._conn, project)

    def searched(self) -> Mapping[str, str]:
        """Return the fingerprint each session had when it was last searched."""
        return dict(self._conn.execute("SELECT session_id, fingerprint FROM detected_sessions"))

    def replace(self, session_id: str, candidates: Sequence[Candidate], fingerprint: str) -> None:
        """Make these the only candidates of a session. Unchanged ones keep their identity."""
        with transaction(self._conn):
            self._delete_missing(session_id, candidates)
            for candidate in candidates:
                self._save(session_id, candidate)
            self._conn.execute(
                "INSERT OR REPLACE INTO detected_sessions VALUES (?, ?)", (session_id, fingerprint)
            )

    def _delete_missing(self, session_id: str, candidates: Sequence[Candidate]) -> None:
        current = {candidate.candidate_id for candidate in candidates}
        rows = self._conn.execute(
            "SELECT candidate_id FROM candidates WHERE session_id = ?", (session_id,)
        ).fetchall()
        stale = [(row[0],) for row in rows if row[0] not in current]
        # Human answers are expensive, so an answered candidate stays even if it is outdated.
        self._conn.executemany(
            "DELETE FROM labels WHERE candidate_id = ? AND answer IS NULL", stale
        )
        self._conn.executemany(
            """
            DELETE FROM candidates
            WHERE candidate_id = ? AND candidate_id NOT IN (SELECT candidate_id FROM labels)
            """,
            stale,
        )

    def _save(self, session_id: str, candidate: Candidate) -> None:
        self._conn.execute(
            """
            INSERT INTO candidates VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (candidate_id) DO UPDATE SET
                window = excluded.window, window_hash = excluded.window_hash
            """,
            (
                candidate.candidate_id,
                session_id,
                candidate.occurred_at,
                candidate.window,
                candidate.window_hash,
            ),
        )
        self._conn.execute(
            "DELETE FROM candidate_signals WHERE candidate_id = ?", (candidate.candidate_id,)
        )
        self._conn.executemany(
            "INSERT INTO candidate_signals VALUES (?, ?, ?)",
            [
                (candidate.candidate_id, name, version)
                for name, version in candidate.signals.items()
            ],
        )
