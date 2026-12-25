"""Remembers which rules the model recognised as the same instruction."""

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import astuple, dataclass

from rearview.clock import now_utc


@dataclass(frozen=True, slots=True)
class RuleGroup:
    """joins is a rule of the cluster this group was added to, or None for a new group."""

    joins: str | None
    rules: tuple[str, ...]
    reason: str


class ConsolidationRepository:
    def __init__(self, conn: sqlite3.Connection, model: str, prompt_version: str) -> None:
        self._conn = conn
        self.model = model
        self.prompt_version = prompt_version

    def find(self, input_hash: str) -> Sequence[RuleGroup] | None:
        row = self._conn.execute(
            """
            SELECT groups FROM consolidations
            WHERE input_hash = ? AND model = ? AND prompt_version = ?
            """,
            (input_hash, self.model, self.prompt_version),
        ).fetchone()
        return None if row is None else _decode(row[0])

    def latest(self) -> Sequence[RuleGroup]:
        row = self._conn.execute(
            """
            SELECT groups FROM consolidations WHERE model = ? AND prompt_version = ?
            ORDER BY created_at DESC, rowid DESC LIMIT 1
            """,
            (self.model, self.prompt_version),
        ).fetchone()
        return [] if row is None else _decode(row[0])

    def save(self, input_hash: str, groups: Sequence[RuleGroup]) -> None:
        encoded = json.dumps([astuple(group) for group in groups], ensure_ascii=False)
        self._conn.execute(
            "INSERT OR REPLACE INTO consolidations VALUES (?, ?, ?, ?, ?)",
            (input_hash, self.model, self.prompt_version, encoded, now_utc()),
        )


def _decode(stored: str) -> list[RuleGroup]:
    return [RuleGroup(joins, tuple(rules), reason) for joins, rules, reason in json.loads(stored)]
