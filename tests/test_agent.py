"""The stream reader, on synthetic events in the shape the real CLI prints."""

import json
from pathlib import Path

from rearview.actions import Outcome
from rearview.llm import RateLimitedError
from rearview.replay.agent import child_environment
from rearview.replay.stream import StreamReader, read_loaded_files
from rearview.replay.types import Stop


def tool_use(number: int, command: str) -> dict[str, object]:
    use = {"type": "tool_use", "id": f"t{number}", "name": "Bash", "input": {"command": command}}
    return {"type": "assistant", "message": {"content": [use]}}


def result(**changes: object) -> dict[str, object]:
    usage = {"input_tokens": 5, "output_tokens": 7}
    body = {"type": "result", "subtype": "success", "is_error": False, "result": "Done."}
    return {**body, "usage": usage, "total_cost_usd": 0.5, "modelUsage": {"big": {}}, **changes}


def read(*events: dict[str, object]) -> StreamReader:
    reader = StreamReader()
    for event in events:
        reader.feed(json.dumps(event))
    return reader


def test_actions_with_their_outcomes() -> None:
    failed = {"type": "tool_result", "tool_use_id": "t2", "is_error": True}
    reader = read(
        tool_use(1, "npm i"),
        {"type": "system", "subtype": "permission_denied", "tool_use_id": "t1"},
        {"type": "user", "message": {"content": [{**failed, "tool_use_id": "t1"}]}},
        tool_use(2, "false"),
        {"type": "user", "message": {"content": [failed]}},
        tool_use(3, "ls"),
        {"type": "user", "message": {"content": "text"}},
        result(),
    )
    outcomes = [action.outcome for action in reader.log.actions]
    assert outcomes == [Outcome.DENIED, Outcome.FAILED, Outcome.RAN]
    assert (reader.log.finished, reader.log.final_text) == (True, "Done.")
    assert (reader.stop, reader.model, reader.usage.output_tokens) == (Stop.FINISHED, "big", 7)


def test_unreadable_lines_are_skipped() -> None:
    reader = StreamReader()
    for line in ("", "not json", "[]", '{"type": "assistant"}'):
        reader.feed(line)
    assert reader.log.actions == ()
    assert (reader.stop, reader.log.finished) == (Stop.FAILED, False)
    assert reader.error is not None


def test_limits_are_not_failures() -> None:
    for subtype in ("error_max_turns", "error_max_budget_usd"):
        reader = read(tool_use(1, "ls"), result(subtype=subtype, is_error=True))
        assert (reader.stop, reader.error, reader.log.finished) == (Stop.LIMIT, None, False)


def test_our_own_interrupt_is_not_a_failure() -> None:
    reader = read(tool_use(1, "ls"))
    reader.interrupted_as = Stop.DECIDED
    reader.feed(json.dumps(result(subtype="error_during_execution", is_error=True)))
    assert (reader.stop, reader.error, reader.log.finished) == (Stop.DECIDED, None, False)


def test_rate_limit() -> None:
    reader = read(result(is_error=True, api_error_status=429))
    assert isinstance(reader.error, RateLimitedError)
    assert reader.stop is Stop.FAILED


def test_loaded_files(tmp_path: Path) -> None:
    log = tmp_path / "loaded.jsonl"
    assert read_loaded_files(log) == ()
    log.write_text('{"file_path": "/a/CLAUDE.md"}\nbroken\n{"other": 1}\n')
    assert read_loaded_files(log) == (Path("/a/CLAUDE.md"),)


def test_environment_is_an_allowlist() -> None:
    env = {
        "PATH": "/bin",
        "HOME": "/home/x",
        "ANTHROPIC_API_KEY": "k",
        "AWS_SECRET_ACCESS_KEY": "k",
        "CLAUDE_CODE_SESSION_ID": "parent",
        "GITHUB_TOKEN": "k",
    }
    child = child_environment(env, use_api_key=False)
    assert child["REARVIEW_INTERNAL"] == "1"
    assert {name for name in env if name in child} == {"PATH", "HOME"}
    assert child_environment(env, use_api_key=True)["ANTHROPIC_API_KEY"] == "k"
