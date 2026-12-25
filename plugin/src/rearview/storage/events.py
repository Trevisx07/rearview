"""Writes events so that every real-world moment is stored once."""

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass

from rearview.models import Event, Source
from rearview.redact import redact_text
from rearview.storage.connection import transaction

_UPSERT_SESSION = """
INSERT INTO sessions (session_id, project, first_event_at, last_event_at)
VALUES (:session_id, :project, :occurred_at, :occurred_at)
ON CONFLICT (session_id) DO UPDATE SET
    first_event_at = min(first_event_at, excluded.first_event_at),
    last_event_at = max(last_event_at, excluded.last_event_at)
WHERE excluded.first_event_at < first_event_at OR excluded.last_event_at > last_event_at
"""

# Resumed sessions copy records, and some copies lose their prompt id. If the copy was stored
# first, the original fills the gap so that live rows can still be matched.
_INSERT_EVENT = """
INSERT INTO events (
    record_id, moment_key, session_id, kind, source, occurred_at, cwd, git_branch, prompt_id,
    agent_id, tool_name, tool_use_id, input_hash, prompt_origin, denied_by, payload, truncated
) VALUES (
    :record_id, :moment_key, :session_id, :kind, :source, :occurred_at, :cwd, :git_branch,
    :prompt_id, :agent_id, :tool_name, :tool_use_id, :input_hash, :prompt_origin, :denied_by,
    :payload, :truncated
)
ON CONFLICT (record_id) DO UPDATE SET
    prompt_id = excluded.prompt_id,
    moment_key = excluded.moment_key
WHERE prompt_id IS NULL AND excluded.prompt_id IS NOT NULL
"""

_TRANSCRIPT_HAS_MOMENT = """
SELECT 1 FROM events WHERE moment_key = ? AND source = 'transcript' LIMIT 1
"""

_KNOWN_RECORD = "SELECT 1 FROM events WHERE record_id = ?"

_DROP_LIVE_ROWS = "DELETE FROM events WHERE moment_key = ? AND source = 'hook'"


@dataclass(frozen=True, slots=True)
class WriteResult:
    added: int = 0
    known: int = 0
    replaced: int = 0

    def __add__(self, other: "WriteResult") -> "WriteResult":
        return WriteResult(
            added=self.added + other.added,
            known=self.known + other.known,
            replaced=self.replaced + other.replaced,
        )


class EventRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def record(self, events: Iterable[Event]) -> WriteResult:
        """Store events in one transaction. Safe to repeat with the same events."""
        total = WriteResult()
        with transaction(self._conn):
            for event in events:
                total += self._record_one(event)
        return total

    def _record_one(self, event: Event) -> WriteResult:
        if event.source is Source.HOOK and self._exists(_TRANSCRIPT_HAS_MOMENT, event.moment_key):
            return WriteResult(known=1)
        is_known = self._exists(_KNOWN_RECORD, event.record_id)
        row = _to_row(event)
        if not is_known:
            self._conn.execute(_UPSERT_SESSION, row)
        self._conn.execute(_INSERT_EVENT, row)
        replaced = 0
        if event.source is Source.TRANSCRIPT:
            replaced = self._conn.execute(_DROP_LIVE_ROWS, (event.moment_key,)).rowcount
        return WriteResult(added=int(not is_known), known=int(is_known), replaced=replaced)

    def _exists(self, query: str, key: str) -> bool:
        return self._conn.execute(query, (key,)).fetchone() is not None


def _to_row(event: Event) -> dict[str, str | int | None]:
    return {
        "record_id": event.record_id,
        "moment_key": event.moment_key,
        "session_id": event.session_id,
        "kind": event.kind,
        "source": event.source,
        "occurred_at": event.occurred_at,
        "project": redact_text(event.project),
        "cwd": redact_text(event.cwd),
        "git_branch": redact_text(event.git_branch) if event.git_branch else None,
        "prompt_id": event.prompt_id,
        "agent_id": event.agent_id,
        "tool_name": event.tool_name,
        "tool_use_id": event.tool_use_id,
        "input_hash": event.input_hash,
        "prompt_origin": event.prompt_origin,
        "denied_by": event.denied_by,
        "payload": json.dumps(dict(event.payload.fields), ensure_ascii=False),
        "truncated": int(event.payload.truncated),
    }
