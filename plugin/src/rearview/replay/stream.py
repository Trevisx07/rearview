"""Follows the event stream of a running claude -p."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path

from rearview.actions import Action, ActionLog, Outcome, action_from_tool
from rearview.jsontypes import JsonObject, get_object, get_str
from rearview.llm import ErrorKind, LlmError, Usage
from rearview.llm.results import find_api_error, read_duration_ms, read_model, read_usage
from rearview.replay.types import Stop


class StreamReader:
    """interrupted_as is set by whoever stops the run, before the result arrives."""

    def __init__(self) -> None:
        self.interrupted_as: Stop | None = None
        self._actions: dict[str, Action] = {}
        self._result: JsonObject = {}

    def feed(self, line: str) -> None:
        try:
            event = json.loads(line)
        except ValueError:
            return
        if not isinstance(event, dict):
            return
        kind = event.get("type")
        if kind == "result":
            self._result = event
        elif kind == "system" and event.get("subtype") == "permission_denied":
            self._mark(get_str(event, "tool_use_id"), Outcome.DENIED)
        elif kind in ("assistant", "user"):
            content = get_object(event, "message").get("content")
            for block in content if isinstance(content, list) else []:
                if isinstance(block, Mapping):
                    self._read_block(block)

    def _read_block(self, block: JsonObject) -> None:
        if block.get("type") == "tool_use":
            tool = get_str(block, "name") or "Tool"
            action = action_from_tool(tool, get_object(block, "input"))
            self._actions[get_str(block, "id") or str(len(self._actions))] = action
        elif block.get("type") == "tool_result" and block.get("is_error"):
            self._mark(get_str(block, "tool_use_id"), Outcome.FAILED)

    def _mark(self, tool_use_id: str | None, outcome: Outcome) -> None:
        action = self._actions.get(tool_use_id or "")
        # A denied call also reports an error result. Denied says more.
        if tool_use_id and action and action.outcome is not Outcome.DENIED:
            self._actions[tool_use_id] = replace(action, outcome=outcome)

    @property
    def log(self) -> ActionLog:
        finished = self.stop is Stop.FINISHED
        text = (get_str(self._result, "result") or "") if finished else ""
        return ActionLog(tuple(self._actions.values()), finished, text)

    @property
    def stop(self) -> Stop:
        if self.interrupted_as:
            return self.interrupted_as
        if str(self._result.get("subtype")).startswith("error_max"):
            return Stop.LIMIT
        return Stop.FAILED if self.error else Stop.FINISHED

    @property
    def error(self) -> LlmError | None:
        limited = str(self._result.get("subtype")).startswith("error_max")
        if self.interrupted_as or limited:
            return None
        if not self._result:
            return LlmError(ErrorKind.TRANSIENT, "claude ended without a result")
        return find_api_error(self._result)

    @property
    def model(self) -> str | None:
        return read_model(self._result)

    @property
    def usage(self) -> Usage:
        return read_usage(self._result)

    @property
    def duration_ms(self) -> int:
        return read_duration_ms(self._result)


def read_loaded_files(log: Path) -> Sequence[Path]:
    """The instruction files our hook saw. Without a log nothing was loaded."""
    try:
        lines = log.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ()
    found = []
    for line in lines:
        try:
            path = json.loads(line).get("file_path")
        except (ValueError, AttributeError):
            continue
        if isinstance(path, str):
            found.append(Path(path))
    return tuple(found)
