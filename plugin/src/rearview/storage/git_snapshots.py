"""Stores what is known about the repository at each prompt."""

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from rearview.git_state import GitPrecision, GitState

# A hook fires a moment after the transcript timestamp of the same prompt.
_SAME_MOMENT_SECONDS = 5

_PROMPTS_WITHOUT_SNAPSHOT = """
SELECT event.session_id, event.occurred_at, event.git_branch, session.project
FROM events AS event JOIN sessions AS session USING (session_id)
WHERE event.kind = 'user_prompt'
  AND event.source = 'transcript'
  AND event.git_branch IS NOT NULL
  AND NOT EXISTS (
        SELECT 1 FROM git_snapshots AS snapshot
        WHERE snapshot.session_id = event.session_id
          AND abs(julianday(snapshot.observed_at) - julianday(event.occurred_at)) * 86400 < ?
  )
ORDER BY session.project, event.git_branch, event.occurred_at
"""


@dataclass(frozen=True, slots=True)
class PromptWithoutSnapshot:
    session_id: str
    occurred_at: str
    branch: str
    project: str


class GitSnapshotRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def record(self, session_id: str, observed_at: str, state: GitState) -> None:
        self._conn.execute(
            "INSERT OR IGNORE INTO git_snapshots VALUES (?, ?, ?, ?, ?, ?)",
            (
                session_id,
                observed_at,
                state.precision,
                state.commit,
                state.branch,
                None if state.dirty is None else int(state.dirty),
            ),
        )

    def prompts_without_snapshot(self) -> Sequence[PromptWithoutSnapshot]:
        rows = self._conn.execute(_PROMPTS_WITHOUT_SNAPSHOT, (_SAME_MOMENT_SECONDS,))
        return [PromptWithoutSnapshot(*row) for row in rows]

    def state_at(self, session_id: str, occurred_at: str) -> GitState | None:
        """What is known about the repository at a prompt. An exact observation wins."""
        row = self._conn.execute(
            """
            SELECT precision, commit_sha, branch, dirty FROM git_snapshots
            WHERE session_id = ?
              AND abs(julianday(observed_at) - julianday(?)) * 86400 < ?
            ORDER BY precision = 'exact' DESC, precision = 'inferred' DESC LIMIT 1
            """,
            (session_id, occurred_at, _SAME_MOMENT_SECONDS),
        ).fetchone()
        if row is None:
            return None
        dirty = None if row["dirty"] is None else bool(row["dirty"])
        return GitState(GitPrecision(row["precision"]), row["commit_sha"], row["branch"], dirty)
