"""Maps hook payloads to events."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from rearview.jsontypes import JsonObject, JsonValue, get_str
from rearview.models import (
    DeniedBy,
    Event,
    EventKind,
    Source,
    interrupt_moment,
    prompt_moment,
    record_moment,
    tool_moment,
    turn_moment,
)
from rearview.payload import build_payload, fingerprint
from rearview.prompts import classify_prompt


@dataclass(frozen=True, slots=True)
class _HookSpec:
    """What to keep from one hook event. fields maps a payload field to its hook field."""

    kind: EventKind
    fields: Mapping[str, str]
    moment: Callable[[str], str] | None = None
    moment_id: str = "prompt_id"
    denied_by: DeniedBy | None = None


_SPECS: Mapping[str, _HookSpec] = {
    "SessionStart": _HookSpec(EventKind.SESSION_STARTED, {"source": "source", "model": "model"}),
    "UserPromptSubmit": _HookSpec(EventKind.USER_PROMPT, {"text": "prompt"}, prompt_moment),
    "PostToolUse": _HookSpec(
        EventKind.TOOL_SUCCEEDED,
        {"input": "tool_input", "output": "tool_response"},
        tool_moment,
        "tool_use_id",
    ),
    "PostToolUseFailure": _HookSpec(
        EventKind.TOOL_FAILED,
        {"input": "tool_input", "output": "error"},
        tool_moment,
        "tool_use_id",
    ),
    "PermissionRequest": _HookSpec(EventKind.PERMISSION_REQUESTED, {"input": "tool_input"}),
    "PermissionDenied": _HookSpec(
        EventKind.TOOL_DENIED,
        {"input": "tool_input", "output": "reason"},
        tool_moment,
        "tool_use_id",
        DeniedBy.AUTO_MODE,
    ),
    "Interrupt": _HookSpec(
        EventKind.INTERRUPTED, {"source": "source", "reason": "reason"}, interrupt_moment
    ),
    "Stop": _HookSpec(EventKind.TURN_ENDED, {"text": "last_assistant_message"}, turn_moment),
    "SessionEnd": _HookSpec(EventKind.SESSION_ENDED, {"reason": "reason"}),
}


def event_from_hook(payload: JsonObject, project: str | None, now: str) -> Event | None:
    """Return the event to store, or None if this payload carries nothing usable."""
    spec = _SPECS.get(get_str(payload, "hook_event_name") or "")
    session_id = get_str(payload, "session_id")
    if spec is None or session_id is None:
        return None
    tool_use_id = get_str(payload, "tool_use_id")
    if spec.moment is tool_moment and tool_use_id is None:
        return None

    content = {name: payload.get(field) for name, field in spec.fields.items()}
    natural_id = get_str(payload, spec.moment_id) if spec.moment else None
    moment = spec.moment(natural_id) if spec.moment and natural_id else None
    identity: list[JsonValue] = [moment or f"{session_id} {now}", spec.kind.value, content]
    record_id = f"hook:{fingerprint(identity)}"
    cwd = get_str(payload, "cwd") or ""
    tool_input = payload.get("tool_input")
    prompt = get_str(payload, "prompt")
    return Event(
        record_id=record_id,
        moment_key=moment or record_moment(record_id),
        session_id=session_id,
        kind=spec.kind,
        source=Source.HOOK,
        occurred_at=now,
        project=project or cwd,
        cwd=cwd,
        payload=build_payload(content),
        prompt_id=get_str(payload, "prompt_id"),
        agent_id=get_str(payload, "agent_id"),
        tool_name=get_str(payload, "tool_name"),
        tool_use_id=tool_use_id,
        input_hash=fingerprint(tool_input) if tool_input is not None else None,
        prompt_origin=classify_prompt(prompt) if prompt else None,
        denied_by=spec.denied_by,
    )
