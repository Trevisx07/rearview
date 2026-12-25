import json
import os
import subprocess
import sys
import time
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest

from rearview.capture import run
from rearview.capture.normalize import event_from_hook
from rearview.config import (
    CLI_BUSY_TIMEOUT_MS,
    DATABASE_NAME,
    ERROR_LOG_NAME,
    HOME_ENV,
    INTERNAL_ENV,
    MAX_ERROR_LOG_BYTES,
    PROJECT_DIR_ENV,
)
from rearview.models import DeniedBy, Event, EventKind, PromptOrigin
from rearview.storage.connection import open_database

PLUGIN_DIR = Path(__file__).parents[1] / "plugin"
HOOK = PLUGIN_DIR / "hooks" / "capture.py"
PROMPT_PAYLOAD = {
    "session_id": "s1",
    "prompt_id": "p1",
    "cwd": "/work/demo",
    "hook_event_name": "UserPromptSubmit",
    "prompt": "hello",
}
# On top of bare Python. It takes about 45 ms on the development machine.
HOOK_BUDGET_S = 0.090
NOW = "2026-12-01T10:00:00.000Z"
COMMON = {
    "session_id": "s1",
    "prompt_id": "p1",
    "transcript_path": "/home/sam/.claude/projects/-work-demo/s1.jsonl",
    "cwd": "/work/demo/src",
    "permission_mode": "default",
}
BASH = {"tool_name": "Bash", "tool_input": {"command": "npm test"}}


def hook(name: str, **fields: Any) -> dict[str, Any]:
    return {**COMMON, "hook_event_name": name, **fields}


def normalize(name: str, **fields: Any) -> Event:
    event = event_from_hook(hook(name, **fields), project="/work/demo", now=NOW)
    assert event is not None
    return event


@pytest.mark.parametrize(
    ("name", "fields", "kind", "moment", "payload"),
    [
        (
            "UserPromptSubmit",
            {"prompt": "use pnpm"},
            EventKind.USER_PROMPT,
            "prompt:p1",
            {"text": "use pnpm"},
        ),
        (
            "PostToolUse",
            {**BASH, "tool_use_id": "t1", "tool_response": {"stdout": "ok"}},
            EventKind.TOOL_SUCCEEDED,
            "tool:t1",
            {"input": '{"command": "npm test"}', "output": '{"stdout": "ok"}'},
        ),
        (
            "PostToolUseFailure",
            {**BASH, "tool_use_id": "t1", "error": "Exit code 1"},
            EventKind.TOOL_FAILED,
            "tool:t1",
            {"input": '{"command": "npm test"}', "output": "Exit code 1"},
        ),
        (
            "PermissionDenied",
            {**BASH, "tool_use_id": "t1", "reason": "[Rule]"},
            EventKind.TOOL_DENIED,
            "tool:t1",
            {"input": '{"command": "npm test"}', "output": "[Rule]"},
        ),
        (
            "Interrupt",
            {"source": "user", "reason": "permission_denied"},
            EventKind.INTERRUPTED,
            "interrupt:p1",
            {"source": "user", "reason": "permission_denied"},
        ),
        (
            "Stop",
            {"last_assistant_message": "Done."},
            EventKind.TURN_ENDED,
            "turn:p1",
            {"text": "Done."},
        ),
    ],
)
def test_matchable_events(
    name: str, fields: dict[str, Any], kind: EventKind, moment: str, payload: dict[str, str]
) -> None:
    event = normalize(name, **fields)
    assert (event.kind, event.moment_key, event.payload.fields) == (kind, moment, payload)
    assert (event.session_id, event.project, event.cwd) == ("s1", "/work/demo", "/work/demo/src")


@pytest.mark.parametrize(
    ("name", "fields", "kind", "payload"),
    [
        (
            "SessionStart",
            {"source": "startup", "model": "m"},
            EventKind.SESSION_STARTED,
            {"source": "startup", "model": "m"},
        ),
        ("SessionEnd", {"reason": "other"}, EventKind.SESSION_ENDED, {"reason": "other"}),
        (
            "PermissionRequest",
            BASH,
            EventKind.PERMISSION_REQUESTED,
            {"input": '{"command": "npm test"}'},
        ),
    ],
)
def test_live_only_events(
    name: str, fields: dict[str, Any], kind: EventKind, payload: dict[str, str]
) -> None:
    event = normalize(name, **fields)
    assert (event.kind, event.payload.fields) == (kind, payload)
    assert event.moment_key == f"record:{event.record_id}"


def test_auto_mode_denial_is_attributed() -> None:
    event = normalize("PermissionDenied", **BASH, tool_use_id="t1", reason="x")
    assert event.denied_by is DeniedBy.AUTO_MODE


def test_subagent_tool_calls_keep_their_agent() -> None:
    event = normalize("PostToolUse", **BASH, tool_use_id="t1", agent_id="a1")
    assert event.agent_id == "a1"


@pytest.mark.parametrize(
    ("prompt", "origin"),
    [
        ("no, use pnpm", PromptOrigin.UNKNOWN),
        ("/home/sam/notes.md is the file", PromptOrigin.UNKNOWN),
        ("/deploy staging", PromptOrigin.COMMAND),
        ("<task-notification>\nfinished", PromptOrigin.AUTOMATED),
    ],
)
def test_live_prompt_origin(prompt: str, origin: PromptOrigin) -> None:
    assert normalize("UserPromptSubmit", prompt=prompt).prompt_origin is origin


@pytest.mark.parametrize(
    "payload", [{}, hook("SomethingNew"), {"hook_event_name": "Stop"}, hook("PostToolUse", **BASH)]
)
def test_unusable_payloads_are_ignored(payload: dict[str, Any]) -> None:
    assert event_from_hook(payload, project=None, now=NOW) is None


def hook_command(event_name: str) -> list[str]:
    config = json.loads((PLUGIN_DIR / "hooks" / "hooks.json").read_text())
    entry = config["hooks"][event_name][0]["hooks"][0]
    command = [entry["command"], *entry["args"]]
    return [part.replace("${CLAUDE_PLUGIN_ROOT}", str(PLUGIN_DIR)) for part in command]


def fire(home: Path, stdin: bytes, **env: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        hook_command("PostToolUse"),
        input=stdin,
        capture_output=True,
        timeout=30,
        check=False,
        env={**os.environ, HOME_ENV: str(home), PROJECT_DIR_ENV: "/work/demo", **env},
    )


def stored(home: Path) -> list[tuple[str, str]]:
    with open_database(home / DATABASE_NAME, CLI_BUSY_TIMEOUT_MS) as conn:
        return [tuple(row) for row in conn.execute("SELECT kind, payload FROM events")]


def test_process_writes_one_redacted_row_and_stays_silent(tmp_path: Path) -> None:
    secret = "ghp_" + "Z" * 36
    payload = hook("PostToolUse", **BASH, tool_use_id="t1", tool_response=f"token {secret}")
    result = fire(tmp_path, json.dumps(payload).encode())
    assert (result.returncode, result.stdout, result.stderr) == (0, b"", b"")
    [(kind, stored_payload)] = stored(tmp_path)
    assert kind == "tool_succeeded"
    assert secret not in stored_payload
    assert "[REDACTED:github]" in stored_payload


@pytest.mark.parametrize("stdin", [b"", b"not json", b"[1, 2]", b"\xff\xfe\x00", b"[" * 200_000])
def test_process_survives_garbage(tmp_path: Path, stdin: bytes) -> None:
    result = fire(tmp_path, stdin)
    assert (result.returncode, result.stdout, result.stderr) == (0, b"", b"")


def test_process_survives_an_unusable_home(tmp_path: Path) -> None:
    blocked = tmp_path / "file"
    blocked.write_text("in the way")
    result = fire(blocked, json.dumps(hook("Stop", last_assistant_message="Done.")).encode())
    assert (result.returncode, result.stdout, result.stderr) == (0, b"", b"")


def test_internal_runs_are_not_captured(tmp_path: Path) -> None:
    home = tmp_path / "home"
    payload = json.dumps(hook("Stop", last_assistant_message="Done.")).encode()
    result = fire(home, payload, **{INTERNAL_ENV: "1"})
    assert result.returncode == 0
    assert not home.exists()


def test_failures_are_logged_without_content(tmp_path: Path) -> None:
    run(BytesIO(b"private words that are not json"), {HOME_ENV: str(tmp_path)})
    log = (tmp_path / ERROR_LOG_NAME).read_text()
    assert "JSONDecodeError" in log
    assert "private" not in log


def test_failure_log_stops_growing(tmp_path: Path) -> None:
    log = tmp_path / ERROR_LOG_NAME
    log.write_text("x" * MAX_ERROR_LOG_BYTES)
    run(BytesIO(b"bad"), {HOME_ENV: str(tmp_path)})
    assert log.stat().st_size == MAX_ERROR_LOG_BYTES


def test_hook_imports_only_the_standard_library(tmp_path: Path) -> None:
    probe = (
        "import sys, os, io, runpy\n"
        f"sys.stdin = io.TextIOWrapper(io.BytesIO({json.dumps(hook('Stop'))!r}.encode()))\n"
        f"runpy.run_path({str(HOOK)!r}, run_name='__main__')\n"
        "roots = {name.split('.')[0] for name in sys.modules}\n"
        "print(sorted(r for r in roots - sys.stdlib_module_names if not r.startswith('__')))\n"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-c", probe],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, HOME_ENV: str(tmp_path)},
    )
    assert result.stdout.strip() == "['rearview']"


def test_hook_loads_only_the_modules_it_needs(tmp_path: Path) -> None:
    """Every module costs start-up time, so an addition here has to be deliberate."""
    probe = f"import sys, runpy; runpy.run_path({str(HOOK)!r}); print(*sorted(sys.modules))"
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-c", probe],
        input=json.dumps(PROMPT_PAYLOAD),
        env={**os.environ, HOME_ENV: str(tmp_path)},
        capture_output=True,
        text=True,
        check=True,
    )
    ours = {name.removeprefix("rearview.") for name in result.stdout.split() if "rearview." in name}
    assert ours == {
        "capture",
        "capture.entrypoint",
        "capture.normalize",
        "clock",
        "config",
        "git_state",
        "jsontypes",
        "models",
        "payload",
        "prompts",
        "redact",
        "storage",
        "storage.connection",
        "storage.events",
        "storage.git_snapshots",
        "storage.migrations",
    }


def test_hook_stays_within_its_time_budget(tmp_path: Path) -> None:
    """Compares with bare Python on the same machine. The best of several runs ignores noise."""

    def best(*arguments: str) -> float:
        times = []
        for _ in range(10):
            started = time.perf_counter()
            subprocess.run(
                [sys.executable, "-I", "-S", *arguments],
                input=json.dumps(PROMPT_PAYLOAD).encode(),
                env={**os.environ, HOME_ENV: str(tmp_path)},
                check=True,
            )
            times.append(time.perf_counter() - started)
        return min(times)

    assert best(str(HOOK)) - best("-c", "pass") < HOOK_BUDGET_S


def test_every_hook_uses_the_same_isolated_command() -> None:
    config = json.loads((PLUGIN_DIR / "hooks" / "hooks.json").read_text())["hooks"]
    entries = {name: groups[0]["hooks"][0] for name, groups in config.items()}
    assert len({(entry["command"], *entry["args"]) for entry in entries.values()}) == 1
    synchronous = {name for name, entry in entries.items() if not entry.get("async")}
    assert synchronous == {"Interrupt", "SessionEnd"}
