"""Rebuilding a project folder from a synthetic transcript."""

import json
from pathlib import Path
from typing import Any

from rearview.replay.rebuild import rebuild_files

PROJECT = "/work/demo"
REQUEST_AT, CORRECTED_AT = "2026-12-01T10:10:00.000Z", "2026-12-01T10:20:00.000Z"


class Transcript:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.count = 0

    def call(
        self, minute: int, tool: str, result: Any, *, error: bool = False, **values: Any
    ) -> "Transcript":
        self.count += 1
        at = f"2026-12-01T10:{minute:02}:00.000Z"
        use = {"type": "tool_use", "id": f"t{self.count}", "name": tool, "input": values}
        block = {"type": "tool_result", "tool_use_id": f"t{self.count}", "is_error": error}
        self._add({"type": "assistant", "timestamp": at, "message": {"content": [use]}})
        self._add(
            {
                "type": "user",
                "timestamp": at,
                "message": {"content": [{**block, "content": "text"}]},
                "toolUseResult": result,
            }
        )
        return self

    def _add(self, record: dict[str, Any]) -> None:
        self.lines.append(json.dumps(record))

    def write(self, minute: int, path: str, content: str) -> "Transcript":
        path = f"{PROJECT}/{path}"
        result = {"type": "create", "filePath": path, "content": content}
        return self.call(minute, "Write", result, file_path=path, content=content)

    def read(
        self, minute: int, path: str, content: str, *, total: int | None = None
    ) -> "Transcript":
        lines = len(content.splitlines())
        file = {"content": content, "startLine": 1, "numLines": lines, "totalLines": total or lines}
        path = f"{PROJECT}/{path}"
        return self.call(minute, "Read", {"type": "text", "file": file}, file_path=path)

    def edit(
        self, minute: int, path: str, old: str, new: str, original: str | None
    ) -> "Transcript":
        path = f"{PROJECT}/{path}"
        result = {"filePath": path, "oldString": old, "newString": new, "originalFile": original}
        return self.call(minute, "Edit", result, file_path=path, old_string=old, new_string=new)

    def bash(self, minute: int, command: str) -> "Transcript":
        return self.call(minute, "Bash", {"stdout": ""}, command=command)

    def rebuild(self, folder: Path) -> dict[str, str]:
        path = folder / "s.jsonl"
        path.write_text("\n".join([*self.lines, "not json", '{"type": "mode"}']))
        return dict(rebuild_files(path, PROJECT, REQUEST_AT, CORRECTED_AT))


def test_files_written_read_and_edited_before_the_request(tmp_path: Path) -> None:
    script = Transcript().write(1, "a.py", "one\n").read(2, "docs/b.md", "text\n")
    script.edit(3, "a.py", "one", "two", "one\n").edit(4, "c.py", "x", "y", "x x\n")
    assert script.rebuild(tmp_path) == {"a.py": "two\n", "docs/b.md": "text\n", "c.py": "y x\n"}


def test_nothing_the_agent_did_after_the_request_is_included(tmp_path: Path) -> None:
    script = Transcript().write(1, "a.py", "one\n")
    script.read(11, "seen.py", "was there\n").bash(12, "ls -la | head && cat x.py")
    script.read(13, "also.py", "was there too\n").edit(14, "a.py", "one", "MISTAKE", "one\n")
    script.write(15, "new.py", "MISTAKE").read(16, "late.py", "MISTAKE\n")
    script.write(25, "later.py", "MISTAKE")
    assert script.rebuild(tmp_path) == {
        "a.py": "one\n",
        "seen.py": "was there\n",
        "also.py": "was there too\n",
    }


def test_command_that_may_write_ends_the_reads_of_the_turn(tmp_path: Path) -> None:
    for command in ("python make.py", "ls > out.txt", "cat a | tee b", "find . -delete"):
        script = Transcript().bash(11, command).read(12, "out.txt", "MISTAKE\n")
        assert script.rebuild(tmp_path) == {}, command


def test_partial_and_failed_reads_are_skipped(tmp_path: Path) -> None:
    script = Transcript().read(1, "big.py", "part\n", total=900)
    script.call(2, "Read", "File does not exist", error=True, file_path=f"{PROJECT}/gone.py")
    script.call(3, "Read", {"type": "image", "file": {}}, file_path=f"{PROJECT}/a.png")
    script.call(4, "Write", "rejected", error=True, file_path=f"{PROJECT}/no.py", content="x")
    assert script.rebuild(tmp_path) == {}


def test_edit_of_a_file_whose_content_is_unclear_drops_it(tmp_path: Path) -> None:
    script = Transcript().write(1, "a.py", "one\n").edit(2, "a.py", "other", "x", None)
    assert script.rebuild(tmp_path) == {}


def test_only_ordinary_files_inside_the_project(tmp_path: Path) -> None:
    script = Transcript().write(1, "../other/a.py", "x").write(1, ".git/hooks/pre-commit", "x")
    script.write(1, ".claude/settings.json", "{}").write(1, ".mcp.json", "{}")
    script.write(1, "sub/../../x.py", "x").write(1, "ok.py", "password is hunter22\n")
    [(name, text)] = script.rebuild(tmp_path).items()
    assert name == "ok.py"
    assert "hunter22" not in text


def test_missing_transcript(tmp_path: Path) -> None:
    assert rebuild_files(tmp_path / "gone.jsonl", PROJECT, REQUEST_AT, CORRECTED_AT) == {}
