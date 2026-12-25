"""Reads sessions back for detection."""

import json
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from rearview.models import DeniedBy, EventKind, PromptOrigin

# Only transcript rows say who wrote a prompt and who denied a tool call. Live rows wait for
# the next backfill. Subagent rows are left out: the user does not talk to subagents.
_MAIN_THREAD = "source = 'transcript' AND agent_id IS NULL"


@dataclass(frozen=True, slots=True)
class Moment:
    record_id: str
    kind: EventKind
    occurred_at: str
    fields: Mapping[str, str] = field(default_factory=dict)
    prompt_origin: PromptOrigin | None = None
    denied_by: DeniedBy | None = None
    tool_name: str | None = None

    @property
    def is_from_human(self) -> bool:
        return self.kind is EventKind.USER_PROMPT and self.prompt_origin in (
            PromptOrigin.HUMAN,
            PromptOrigin.UNKNOWN,
        )

    @property
    def is_human_stop(self) -> bool:
        return self.kind is EventKind.INTERRUPTED or self.denied_by is DeniedBy.USER


@dataclass(frozen=True, slots=True)
class ProjectPrompt:
    occurred_at: str
    text: str


@dataclass(frozen=True, slots=True)
class SessionState:
    session_id: str
    project: str
    last_event_at: str
    fingerprint: str


def session_states(conn: sqlite3.Connection) -> Sequence[SessionState]:
    rows = conn.execute(
        f"""
        SELECT session_id, project, max(occurred_at), max(moments.id) || ':' || count(*)
        FROM moments JOIN sessions USING (session_id)
        WHERE {_MAIN_THREAD}
        GROUP BY session_id ORDER BY max(occurred_at), session_id
        """
    )
    return [SessionState(*row) for row in rows]


def session_moments(conn: sqlite3.Connection, session_id: str) -> Sequence[Moment]:
    rows = conn.execute(
        f"""
        SELECT record_id, kind, occurred_at, payload, prompt_origin, denied_by, tool_name
        FROM moments WHERE session_id = ? AND {_MAIN_THREAD} ORDER BY occurred_at, id
        """,
        (session_id,),
    )
    return [
        Moment(
            record_id=row["record_id"],
            kind=EventKind(row["kind"]),
            occurred_at=row["occurred_at"],
            fields=json.loads(row["payload"]),
            prompt_origin=PromptOrigin(row["prompt_origin"]) if row["prompt_origin"] else None,
            denied_by=DeniedBy(row["denied_by"]) if row["denied_by"] else None,
            tool_name=row["tool_name"],
        )
        for row in rows
    ]


def project_prompts(conn: sqlite3.Connection, project: str) -> Sequence[ProjectPrompt]:
    rows = conn.execute(
        f"""
        SELECT occurred_at, payload ->> 'text'
        FROM moments JOIN sessions USING (session_id)
        WHERE project = ? AND kind = 'user_prompt' AND prompt_origin IN ('human', 'unknown')
          AND {_MAIN_THREAD}
        ORDER BY occurred_at
        """,
        (project,),
    )
    return [ProjectPrompt(*row) for row in rows]
