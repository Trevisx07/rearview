"""Writes synthetic transcripts with the record shapes that Claude Code writes."""

import json
from pathlib import Path
from typing import Any

PROJECT = "/work/demo"
REJECTED = "The user doesn't want to proceed with this tool use."


class TranscriptBuilder:
    """Collects records for one session file. Each record gets its own uuid and second."""

    def __init__(self, session_id: str = "s1", **common: Any) -> None:
        self.session_id = session_id
        self.lines: list[str] = []
        self._common = {"cwd": PROJECT, "gitBranch": "main", "isSidechain": False, **common}

    def add(self, record_type: str, **fields: Any) -> "TranscriptBuilder":
        number = len(self.lines)
        record = {
            "type": record_type,
            "uuid": f"{self.session_id}-{number}",
            "timestamp": f"2026-12-01T10:{number // 60:02}:{number % 60:02}.000Z",
            "sessionId": self.session_id,
            "session_id": self.session_id,
            **self._common,
            **fields,
        }
        self.lines.append(json.dumps({k: v for k, v in record.items() if v is not None}))
        return self

    def raw(self, line: str) -> "TranscriptBuilder":
        self.lines.append(line)
        return self

    def prompt(self, text: str, prompt_id: str | None = "p1", **fields: Any) -> "TranscriptBuilder":
        fields.setdefault("origin", {"kind": "human"})
        fields.setdefault("message", {"role": "user", "content": text})
        return self.add("user", promptId=prompt_id, **fields)

    def says(self, text: str, stop_reason: str = "end_turn") -> "TranscriptBuilder":
        content = [{"type": "text", "text": text}]
        return self.add("assistant", message={"content": content, "stop_reason": stop_reason})

    def calls(self, tool_use_id: str, command: str = "npm test") -> "TranscriptBuilder":
        call = {
            "type": "tool_use",
            "id": tool_use_id,
            "name": "Bash",
            "input": {"command": command},
        }
        return self.add("assistant", message={"content": [call], "stop_reason": "tool_use"})

    def result(
        self, tool_use_id: str, output: Any = "ok", is_error: bool = False, **fields: Any
    ) -> "TranscriptBuilder":
        block = {
            "type": "tool_result",
            "tool_use_id": tool_use_id,
            "content": output,
            "is_error": is_error,
        }
        fields.setdefault("promptId", "p1")
        return self.add("user", message={"role": "user", "content": [block]}, **fields)

    def write(self, projects_dir: Path, folder: str = "-work-demo") -> Path:
        path = projects_dir / folder / f"{self.session_id}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(self.lines) + "\n", encoding="utf-8")
        return path
