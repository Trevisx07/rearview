"""Stores the human answers that the judge is measured against."""

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from rearview.clock import now_utc
from rearview.storage.connection import transaction


@dataclass(frozen=True, slots=True)
class JudgedCandidate:
    candidate_id: str
    heuristics: tuple[str, ...]
    is_correction: bool


@dataclass(frozen=True, slots=True)
class SampledCandidate:
    candidate_id: str
    stratum: str
    weight: float


@dataclass(frozen=True, slots=True)
class LabelItem:
    """number counts from 1 in the order the sample is shown. answer is None until given."""

    number: int
    candidate_id: str
    window: str
    answer: str | None


@dataclass(frozen=True, slots=True)
class EvaluatedCase:
    label: bool
    predicted: bool
    weight: float
    heuristics: tuple[str, ...]


class LabelRepository:
    def __init__(self, conn: sqlite3.Connection, model: str, prompt_version: str) -> None:
        self._conn = conn
        self._judge = (model, prompt_version)

    def judged(self) -> Sequence[JudgedCandidate]:
        rows = self._conn.execute(
            """
            SELECT candidate_id, group_concat(heuristic), max(is_correction)
            FROM candidates JOIN candidate_signals USING (candidate_id)
            JOIN verdicts USING (window_hash)
            WHERE model = ? AND prompt_version = ?
            GROUP BY candidate_id ORDER BY candidate_id
            """,
            self._judge,
        )
        return [JudgedCandidate(row[0], _names(row[1]), bool(row[2])) for row in rows]

    def save_sample(self, sample: Sequence[SampledCandidate]) -> None:
        with transaction(self._conn):
            self._conn.executemany(
                "INSERT INTO labels VALUES (?, ?, ?, ?, NULL, NULL)",
                [
                    (item.candidate_id, position, item.stratum, item.weight)
                    for position, item in enumerate(sample)
                ],
            )

    def sample(self) -> Sequence[LabelItem]:
        rows = self._conn.execute(
            """
            SELECT candidate_id, window, answer FROM labels JOIN candidates USING (candidate_id)
            ORDER BY position
            """
        )
        return [LabelItem(number, *row) for number, row in enumerate(rows, start=1)]

    def answer(self, candidate_id: str, answer: str) -> None:
        self._conn.execute(
            "UPDATE labels SET answer = ?, labelled_at = ? WHERE candidate_id = ?",
            (answer, now_utc(), candidate_id),
        )

    def progress(self) -> tuple[int, int]:
        """Return how many of the sampled candidates have an answer, and the sample size."""
        row = self._conn.execute("SELECT count(answer), count(*) FROM labels").fetchone()
        return int(row[0]), int(row[1])

    def evaluated(self) -> Sequence[EvaluatedCase]:
        """Labelled candidates with the current verdict. Skipped ones are left out."""
        rows = self._conn.execute(
            """
            SELECT answer = 'yes', max(is_correction), weight, group_concat(heuristic)
            FROM labels JOIN candidates USING (candidate_id)
            JOIN candidate_signals USING (candidate_id)
            JOIN verdicts USING (window_hash)
            WHERE answer IN ('yes', 'no') AND model = ? AND prompt_version = ?
            GROUP BY candidate_id ORDER BY position
            """,
            self._judge,
        )
        return [EvaluatedCase(bool(row[0]), bool(row[1]), row[2], _names(row[3])) for row in rows]


def _names(joined: str) -> tuple[str, ...]:
    return tuple(sorted(joined.split(",")))
