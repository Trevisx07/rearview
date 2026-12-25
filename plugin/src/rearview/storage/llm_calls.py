"""The log of every model call this tool makes."""

import sqlite3
from dataclasses import astuple, dataclass


@dataclass(frozen=True, slots=True)
class LlmCall:
    """Field order matches the table."""

    session_id: str
    started_at: str
    purpose: str
    model: str
    prompt_version: str
    items: int
    input_tokens: int
    cache_creation_tokens: int
    cache_read_tokens: int
    output_tokens: int
    cost_usd: float
    duration_ms: int
    error: str | None


class LlmCallRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def record(self, call: LlmCall) -> None:
        self._conn.execute(
            "INSERT INTO llm_calls VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            astuple(call),
        )


def internal_session_ids(conn: sqlite3.Connection) -> frozenset[str]:
    """Sessions this tool started itself. They are never treated as user history."""
    return frozenset(row[0] for row in conn.execute("SELECT session_id FROM llm_calls"))
