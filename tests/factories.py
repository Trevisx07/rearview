"""Builders for synthetic events. Nothing here comes from a real session."""

from dataclasses import replace
from typing import Any

from rearview.models import Event, EventKind, Source, prompt_moment, record_moment, tool_moment
from rearview.payload import build_payload

SESSION = "session-1"
PROJECT = "/work/demo"


def make_event(**overrides: Any) -> Event:
    base = Event(
        record_id="record-1",
        moment_key="moment-1",
        session_id=SESSION,
        kind=EventKind.USER_PROMPT,
        source=Source.TRANSCRIPT,
        occurred_at="2026-12-01T10:00:00.000Z",
        project=PROJECT,
        cwd=PROJECT,
        payload=build_payload({"text": "use pnpm"}),
    )
    return replace(base, **overrides)


def make_prompt(source: Source, record: str, prompt_id: str | None, **overrides: Any) -> Event:
    moment = prompt_moment(prompt_id) if prompt_id else record_moment(record)
    return make_event(
        source=source, record_id=record, prompt_id=prompt_id, moment_key=moment, **overrides
    )


def make_tool(source: Source, tool_use_id: str, kind: EventKind, **overrides: Any) -> Event:
    moment = tool_moment(tool_use_id)
    record = moment if source is Source.TRANSCRIPT else f"hook:{moment}"
    return make_event(
        source=source,
        record_id=record,
        moment_key=moment,
        kind=kind,
        tool_use_id=tool_use_id,
        **overrides,
    )
