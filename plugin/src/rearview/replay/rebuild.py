"""Rebuilds a project folder from what a transcript shows of its files.

Best effort: a file the agent never wrote or read in full is missing. Read-only, and nothing
is stored except the number of files.
"""

import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from rearview.clock import normalize_timestamp
from rearview.jsontypes import JsonObject, get_object, get_str
from rearview.redact import redact_text

_MAX_FILE_CHARS = 1_000_000
_MAX_TOTAL_CHARS = 10_000_000
_READING = re.compile(
    r"\s*(?:cd|ls|cat|head|tail|grep|rg|wc|pwd|file|stat|du|df|tree|echo|date|which|sort|uniq|cut"
    r"|git\s+(?:status|log|diff|show|branch)|sed\s+-n)\b"
)
_HARMLESS_REDIRECT = re.compile(r"\d?>(?:&\d|\s*/dev/null)")
_SEPARATOR = re.compile(r"\|\||&&|[;|\n]")
# These would change what the agent is allowed to do.
_UNSAFE_PARTS = frozenset({".git", "..", ".mcp.json"})
_UNSAFE_FILES = frozenset({".claude/settings.json", ".claude/settings.local.json"})


@dataclass(frozen=True, slots=True)
class _Call:
    at: str
    tool: str
    values: JsonObject
    result: JsonObject


@dataclass(slots=True)
class _Folder:
    project: str
    files: dict[str, str] = field(default_factory=dict)

    def name_of(self, call: _Call) -> str | None:
        path = PurePosixPath(get_str(call.values, "file_path") or "")
        if not path.is_relative_to(self.project):
            return None
        name = path.relative_to(self.project)
        unsafe = _UNSAFE_PARTS.intersection(name.parts) or str(name) in _UNSAFE_FILES
        return None if unsafe or not name.parts else str(name)

    def apply(self, call: _Call) -> None:
        name = self.name_of(call)
        if name is None:
            return
        text = _content_after(call, self.files.get(name))
        if text is not None:
            self.files[name] = text
        elif call.tool != "Read":
            self.files.pop(name, None)


def rebuild_files(
    transcript: Path, project: str, request_at: str, corrected_at: str
) -> Mapping[str, str]:
    """File names and contents as they were when the request was made.

    Reads that follow the request still count, up to the first action that may have changed
    something. Everything after that could contain the mistake.
    """
    folder = _Folder(project.rstrip("/"))
    for call in _calls(transcript):
        if call.at >= corrected_at:
            break
        if call.at >= request_at:
            if not _only_reads(call):
                break
            name = folder.name_of(call)
            if name in folder.files:
                continue
        folder.apply(call)
    return _limit(folder.files)


def _calls(transcript: Path) -> Iterator[_Call]:
    """Successful tool calls of the main conversation, in order."""
    waiting: dict[str, JsonObject] = {}
    try:
        lines = transcript.open("rb")
    except OSError:
        return
    with lines:
        for line in lines:
            try:
                record = json.loads(line)
                at = normalize_timestamp(record["timestamp"])
            except (ValueError, KeyError, TypeError, RecursionError):
                continue
            if record.get("isSidechain"):
                continue
            content = get_object(record, "message").get("content")
            for block in content if isinstance(content, list) else []:
                if not isinstance(block, Mapping):
                    continue
                if block.get("type") == "tool_use":
                    waiting[get_str(block, "id") or ""] = block
                elif block.get("type") == "tool_result":
                    use = waiting.pop(get_str(block, "tool_use_id") or "", None)
                    if use and not block.get("is_error"):
                        yield _Call(
                            at=at,
                            tool=get_str(use, "name") or "",
                            values=get_object(use, "input"),
                            result=get_object(record, "toolUseResult"),
                        )


def _content_after(call: _Call, known: str | None) -> str | None:
    """The whole file after the call, or None if the call does not tell."""
    if call.result.get("userModified"):
        return None
    if call.tool == "Write":
        return _text(call.values, "content")
    if call.tool not in ("Read", "Edit", "MultiEdit"):
        return known
    if call.tool == "Read":
        file = get_object(call.result, "file")
        is_whole = file.get("startLine") == 1 and file.get("numLines") == file.get("totalLines")
        return _text(file, "content") if call.result.get("type") == "text" and is_whole else None
    original = _text(call.result, "originalFile")
    return _edit(known if original is None else original, call.values)


def _edit(text: str | None, values: JsonObject) -> str | None:
    edits = values.get("edits")
    for edit in edits if isinstance(edits, list) else [values]:
        if not isinstance(edit, Mapping) or text is None:
            return None
        old, new = _text(edit, "old_string"), _text(edit, "new_string")
        if not old or new is None or old not in text:
            return None
        text = text.replace(old, new, -1 if edit.get("replace_all") else 1)
    return text


def _text(source: JsonObject, key: str) -> str | None:
    value = source.get(key)
    return value if isinstance(value, str) else None


def _only_reads(call: _Call) -> bool:
    if call.tool != "Bash":
        return call.tool in ("Read", "Glob", "Grep")
    command = _HARMLESS_REDIRECT.sub("", get_str(call.values, "command") or "")
    parts = [part for part in _SEPARATOR.split(command) if part.strip()]
    return ">" not in command and all(_READING.match(part) for part in parts)


def _limit(files: Mapping[str, str]) -> Mapping[str, str]:
    kept: dict[str, str] = {}
    total = 0
    for name, text in sorted(files.items()):
        total += len(text)
        if len(text) <= _MAX_FILE_CHARS and total <= _MAX_TOTAL_CHARS:
            kept[name] = redact_text(text)
    return kept
