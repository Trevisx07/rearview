"""Turns transcript records into events.

The transcript format is not a stable API. Anything unexpected is counted and skipped.
"""

import json
import re
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field

from rearview.clock import normalize_timestamp
from rearview.jsontypes import JsonObject, JsonValue, get_object, get_str
from rearview.models import (
    DeniedBy,
    Event,
    EventKind,
    PromptOrigin,
    Source,
    interrupt_moment,
    prompt_moment,
    record_moment,
    tool_moment,
    turn_moment,
)
from rearview.payload import build_payload, fingerprint
from rearview.prompts import classify_prompt

# Known record types that hold no session events. Any other type is reported as unknown.
_BOOKKEEPING_TYPES = frozenset(
    {
        "agent-name",
        "agent-setting",
        "ai-title",
        "api-request",
        "api-request-blob",
        "api-request-route",
        "api-request-shape",
        "atis-latch",
        "call-started",
        "continued-in",
        "cost-state",
        "declined-call",
        "file-history-delta",
        "file-history-snapshot",
        "isolation-latch",
        "last-prompt",
        "mode",
        "permission-mode",
        "queue-operation",
        "session-owner",
        "system",
        "tools-used",
    }
)
_DENIED_BY = {
    "user-rejected": DeniedBy.USER,
    "automode-blocked": DeniedBy.AUTO_MODE,
    "automode-unavailable": DeniedBy.AUTO_MODE,
    "permission-rule": DeniedBy.RULE,
}
_REJECTED_RESULT = "User rejected tool use"
_INTERRUPT_PREFIX = "[Request interrupted by user"
_HIDDEN_FLAGS = ("isCompactSummary", "isVisibleInTranscriptOnly")
_LOCAL_OUTPUT = re.compile(r"\s*<(?:local-command-|bash-(?:input|stdout|stderr))")
_COMMAND_PART = re.compile(r"<command-(name|args)>(.*?)</command-\1>", re.DOTALL)


class _UnreadableRecordError(Exception):
    """A known record type without the fields we rely on."""


@dataclass(slots=True)
class ParseReport:
    unreadable: int = 0
    unknown_types: Counter[str] = field(default_factory=Counter)


@dataclass(frozen=True, slots=True)
class _ToolCall:
    name: str | None
    tool_input: JsonValue


_NO_CALL = _ToolCall(name=None, tool_input=None)


class TranscriptParser:
    """Parses one transcript. It keeps state because results refer back to earlier calls."""

    def __init__(self, project: str) -> None:
        self.report = ParseReport()
        self._project = project
        self._open_calls: dict[str, _ToolCall] = {}
        self._prompt_id: str | None = None

    def parse(self, lines: Iterable[bytes]) -> Iterator[Event]:
        for line in lines:
            if not line.strip():
                continue
            try:
                record = json.loads(line)
                if not isinstance(record, dict):
                    raise _UnreadableRecordError
                events = self._parse_record(record)
            except (ValueError, RecursionError, _UnreadableRecordError):
                self.report.unreadable += 1
                continue
            yield from events

    def _parse_record(self, record: JsonObject) -> list[Event]:
        match get_str(record, "type"):
            case "user":
                return self._parse_user(record)
            case "assistant":
                return self._parse_assistant(record)
            case "attachment":
                return self._parse_attachment(record)
            case known if known in _BOOKKEEPING_TYPES:
                return []
            case unknown:
                self.report.unknown_types[unknown or "(none)"] += 1
                return []

    def _parse_assistant(self, record: JsonObject) -> list[Event]:
        message = _message(record)
        blocks = _blocks(message)
        for block in blocks:
            call_id = get_str(block, "id")
            if block.get("type") == "tool_use" and call_id:
                self._open_calls[call_id] = _ToolCall(get_str(block, "name"), block.get("input"))
        text = _flatten(blocks)
        ends_turn = message.get("stop_reason") == "end_turn" and not record.get("isSidechain")
        if not (ends_turn and text):
            return []
        moment = turn_moment(self._prompt_id) if self._prompt_id else None
        return [self._event(record, EventKind.TURN_ENDED, {"text": text}, moment)]

    def _parse_user(self, record: JsonObject) -> list[Event]:
        is_subagent = bool(record.get("isSidechain"))
        if not is_subagent:
            self._prompt_id = get_str(record, "promptId")
        message = _message(record)
        blocks = _blocks(message)
        results = [block for block in blocks if block.get("type") == "tool_result"]
        if results:
            return [self._tool_event(record, result) for result in results]
        text = _flatten(blocks)
        if is_subagent or not text or _is_hidden(record, text):
            return []
        if text.startswith(_INTERRUPT_PREFIX):
            moment = interrupt_moment(self._prompt_id) if self._prompt_id else None
            return [self._event(record, EventKind.INTERRUPTED, {"text": text}, moment)]
        origin = classify_prompt(text, get_str(get_object(record, "origin"), "kind"))
        return [self._prompt_event(record, _as_typed(text), origin)]

    def _parse_attachment(self, record: JsonObject) -> list[Event]:
        """Messages typed while Claude is working are stored as attachments, not user records."""
        attachment = get_object(record, "attachment")
        if (
            attachment.get("type") != "queued_command"
            or attachment.get("commandMode") != "prompt"
            or record.get("isSidechain")
        ):
            return []
        text = _flatten(_blocks({"content": attachment.get("prompt")}))
        origin = classify_prompt(text, get_str(get_object(attachment, "origin"), "kind"))
        source_id = get_str(attachment, "source_uuid")
        return [self._prompt_event(record, text, origin, source_id)] if text else []

    def _prompt_event(
        self, record: JsonObject, text: str, origin: PromptOrigin, record_id: str | None = None
    ) -> Event:
        moment = prompt_moment(self._prompt_id) if self._prompt_id else None
        return self._event(
            record,
            EventKind.USER_PROMPT,
            {"text": text},
            moment,
            record_id=record_id,
            prompt_origin=origin,
        )

    def _tool_event(self, record: JsonObject, result: JsonObject) -> Event:
        tool_use_id = get_str(result, "tool_use_id")
        if tool_use_id is None:
            raise _UnreadableRecordError
        call = self._open_calls.pop(tool_use_id, _NO_CALL)
        kind, denied_by = _outcome(record, result)
        content = {
            "input": call.tool_input,
            "output": _flatten(_blocks(result)),
            "feedback": get_str(record, "userFeedback"),
        }
        return self._event(
            record,
            kind,
            content,
            tool_moment(tool_use_id),
            record_id=tool_moment(tool_use_id),
            tool_name=call.name,
            tool_use_id=tool_use_id,
            input_hash=fingerprint(call.tool_input) if call.tool_input is not None else None,
            denied_by=denied_by,
        )

    def _event(
        self,
        record: JsonObject,
        kind: EventKind,
        content: Mapping[str, JsonValue],
        moment: str | None,
        *,
        record_id: str | None = None,
        prompt_origin: PromptOrigin | None = None,
        tool_name: str | None = None,
        tool_use_id: str | None = None,
        input_hash: str | None = None,
        denied_by: DeniedBy | None = None,
    ) -> Event:
        record_id = record_id or get_str(record, "uuid")
        # A resumed session copies records and names the session they came from in session_id.
        session_id = get_str(record, "session_id") or get_str(record, "sessionId")
        timestamp = get_str(record, "timestamp")
        if record_id is None or session_id is None or timestamp is None:
            raise _UnreadableRecordError
        return Event(
            record_id=record_id,
            moment_key=moment or record_moment(record_id),
            session_id=session_id,
            kind=kind,
            source=Source.TRANSCRIPT,
            occurred_at=normalize_timestamp(timestamp),
            project=self._project,
            cwd=get_str(record, "cwd") or self._project,
            payload=build_payload(content),
            prompt_id=self._prompt_id,
            agent_id=get_str(record, "agentId"),
            git_branch=get_str(record, "gitBranch"),
            tool_name=tool_name,
            tool_use_id=tool_use_id,
            input_hash=input_hash,
            prompt_origin=prompt_origin,
            denied_by=denied_by,
        )


def _message(record: JsonObject) -> JsonObject:
    message = record.get("message")
    if not isinstance(message, Mapping):
        raise _UnreadableRecordError
    return message


def _blocks(message: JsonObject) -> list[JsonObject]:
    """Content is either plain text or a list of typed blocks. Treat both as blocks."""
    content = message.get("content")
    if content is None:
        return []
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    if isinstance(content, list) and all(isinstance(block, Mapping) for block in content):
        return [block for block in content if isinstance(block, Mapping)]
    raise _UnreadableRecordError


def _flatten(blocks: list[JsonObject]) -> str:
    parts = []
    for block in blocks:
        if block.get("type") == "text":
            parts.append(get_str(block, "text") or "")
        elif block.get("type") in ("image", "document"):
            parts.append(f"[{block['type']}]")
    return "\n".join(part for part in parts if part)


def _outcome(record: JsonObject, result: JsonObject) -> tuple[EventKind, DeniedBy | None]:
    denial = get_str(record, "toolDenialKind")
    # Headless runs label automatic refusals the same way, but record the config as the source.
    refused_by_config = get_object(record, "permissionDecision").get("source") == "config"
    if denial == "user-rejected" and refused_by_config:
        return EventKind.TOOL_DENIED, DeniedBy.UNATTENDED
    if denial:
        return EventKind.TOOL_DENIED, _DENIED_BY.get(denial, DeniedBy.UNKNOWN)
    if record.get("toolUseResult") == _REJECTED_RESULT:
        return EventKind.TOOL_DENIED, DeniedBy.USER
    if result.get("is_error") is True:
        return EventKind.TOOL_FAILED, None
    return EventKind.TOOL_SUCCEEDED, None


def _is_hidden(record: JsonObject, text: str) -> bool:
    """True for text Claude Code added on its own, apart from turns with a stated origin."""
    if any(record.get(flag) for flag in _HIDDEN_FLAGS) or _LOCAL_OUTPUT.match(text):
        return True
    return bool(record.get("isMeta")) and not get_object(record, "origin")


def _as_typed(text: str) -> str:
    parts = {match[1]: match[2].strip() for match in _COMMAND_PART.finditer(text)}
    if "name" not in parts:
        return text
    return f"{parts['name']} {parts.get('args', '')}".strip()
