"""Stores what the judge decided, for one model and prompt version at a time."""

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from rearview.clock import now_utc
from rearview.storage.connection import transaction


@dataclass(frozen=True, slots=True)
class PendingWindow:
    window_hash: str
    window: str


@dataclass(frozen=True, slots=True)
class Verdict:
    window_hash: str
    is_correction: bool
    confidence: float
    category: str
    what_agent_did: str
    what_user_wanted: str
    generalizable: bool
    canonical_rule: str


class VerdictRepository:
    def __init__(self, conn: sqlite3.Connection, model: str, prompt_version: str) -> None:
        self._conn = conn
        self.model = model
        self.prompt_version = prompt_version

    def pending(self) -> Sequence[PendingWindow]:
        """Windows without a verdict, newest first."""
        rows = self._conn.execute(
            """
            SELECT window_hash, window FROM candidates
            WHERE window_hash NOT IN (
                SELECT window_hash FROM verdicts WHERE model = ? AND prompt_version = ?
            )
            GROUP BY window_hash ORDER BY max(occurred_at) DESC, window_hash
            """,
            (self.model, self.prompt_version),
        )
        return [PendingWindow(*row) for row in rows]

    def save(self, verdicts: Sequence[Verdict]) -> None:
        judged_at = now_utc()
        with transaction(self._conn):
            self._conn.executemany(
                "INSERT OR REPLACE INTO verdicts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        verdict.window_hash,
                        self.prompt_version,
                        self.model,
                        int(verdict.is_correction),
                        verdict.confidence,
                        verdict.category,
                        verdict.what_agent_did,
                        verdict.what_user_wanted,
                        int(verdict.generalizable),
                        verdict.canonical_rule,
                        judged_at,
                    )
                    for verdict in verdicts
                ],
            )
