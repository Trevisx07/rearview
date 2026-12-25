import json
import sqlite3
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from rearview.config import INTERNAL_ENV
from rearview.llm import (
    BudgetExhaustedError,
    CallOutcome,
    ClaudeCli,
    ErrorKind,
    LlmClient,
    LlmError,
    LlmRequest,
    RateLimitedError,
    Usage,
)
from rearview.llm.claude_cli import Completed
from rearview.storage.llm_calls import LlmCallRepository

REQUEST = LlmRequest(
    purpose="test",
    model="haiku",
    prompt_version="v1",
    items=2,
    system_prompt="Judge.",
    prompt="case text",
    schema={"type": "object"},
)
GOOD = {
    "is_error": False,
    "subtype": "success",
    "structured_output": {"ok": True},
    "duration_ms": 900,
    "total_cost_usd": 0.01,
    "usage": {
        "input_tokens": 10,
        "cache_creation_input_tokens": 20,
        "cache_read_input_tokens": 30,
        "output_tokens": 40,
    },
    "modelUsage": {"claude-haiku-5-5": {}},
}


class FakeProcess:
    """Stands in for the claude executable and remembers how it was started."""

    def __init__(self, *results: Completed | Exception) -> None:
        self.results = list(results)
        self.argv: list[str] = []
        self.env: Mapping[str, str] = {}
        self.stdin = ""
        self.folder_was_empty = False

    def __call__(
        self, argv: list[str], stdin: str, env: Mapping[str, str], folder: Path, timeout_s: float
    ) -> Completed:
        assert timeout_s > 0
        self.argv, self.stdin, self.env = argv, stdin, env
        self.folder_was_empty = folder.is_dir() and not any(folder.iterdir())
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def reply(**changes: Any) -> Completed:
    body = {key: value for key, value in {**GOOD, **changes}.items() if value is not None}
    return Completed(returncode=0, stdout=json.dumps(body), stderr="")


def send(tmp_path: Path, process: FakeProcess, **options: Any) -> CallOutcome:
    env = {"PATH": "/bin", "ANTHROPIC_API_KEY": "stray", "CLAUDECODE": "1", "HOME": "/home/sam"}
    return ClaudeCli(tmp_path / "scratch", env, execute=process, **options).send(REQUEST)


def test_run_is_isolated_from_the_user_setup(tmp_path: Path) -> None:
    process = FakeProcess(reply())
    outcome = send(tmp_path, process)
    argv = process.argv
    assert argv[argv.index("--setting-sources") + 1] == ""
    assert argv[argv.index("--tools") + 1] == ""
    assert json.loads(argv[argv.index("--settings") + 1]) == {"disableAllHooks": True}
    assert {"--no-session-persistence", "--strict-mcp-config"} <= set(argv)
    assert "--bare" not in argv
    assert argv[argv.index("--session-id") + 1] == outcome.session_id
    assert process.env[INTERNAL_ENV] == "1"
    assert process.folder_was_empty


def test_prompt_travels_on_stdin_only(tmp_path: Path) -> None:
    process = FakeProcess(reply())
    send(tmp_path, process)
    assert process.stdin == "case text"
    assert "case text" not in process.argv


def test_stray_api_key_is_removed_unless_allowed(tmp_path: Path) -> None:
    process = FakeProcess(reply(), reply())
    send(tmp_path, process)
    assert "ANTHROPIC_API_KEY" not in process.env
    assert "CLAUDECODE" not in process.env
    assert process.env["HOME"] == "/home/sam"
    send(tmp_path, process, use_api_key=True)
    assert process.env["ANTHROPIC_API_KEY"] == "stray"


def test_usage_and_resolved_model_are_read(tmp_path: Path) -> None:
    outcome = send(tmp_path, FakeProcess(reply()))
    assert outcome.error is None
    assert outcome.output == {"ok": True}
    assert outcome.model == "claude-haiku-5-5"
    assert outcome.usage == Usage(10, 20, 30, 40, 0.01)


@pytest.mark.parametrize(
    ("result", "kind"),
    [
        (reply(is_error=True, api_error_status=429, result="slow down"), ErrorKind.RATE_LIMIT),
        (reply(is_error=True, result="You've hit your session limit"), ErrorKind.RATE_LIMIT),
        (reply(is_error=True, api_error_status=529, result="overloaded"), ErrorKind.TRANSIENT),
        (reply(is_error=True, api_error_status=401, result="log in"), ErrorKind.PERMANENT),
        (reply(structured_output=None), ErrorKind.TRANSIENT),
        (Completed(1, "not json", "boom"), ErrorKind.TRANSIENT),
        (TimeoutError(), ErrorKind.TRANSIENT),
        (FileNotFoundError(), ErrorKind.PERMANENT),
    ],
)
def test_failures_are_classified(
    tmp_path: Path, result: Completed | Exception, kind: ErrorKind
) -> None:
    outcome = send(tmp_path, FakeProcess(result))
    assert outcome.error is not None
    assert outcome.error.kind is kind
    assert outcome.output is None


def test_error_text_is_not_kept(tmp_path: Path) -> None:
    outcome = send(tmp_path, FakeProcess(reply(is_error=True, result="private words")))
    assert "private" not in repr(outcome)


class FakeTransport:
    def __init__(self, *kinds: ErrorKind | None) -> None:
        self.kinds = list(kinds)

    def send(self, request: LlmRequest) -> CallOutcome:
        good = CallOutcome("s", request.model, Usage(1, 2, 3, 4, 0.5), 7, output={"n": 1})
        kind = self.kinds.pop(0)
        if kind is None:
            return good
        limited = kind is ErrorKind.RATE_LIMIT
        error = RateLimitedError() if limited else LlmError(kind, "x")
        return replace(good, output=None, error=error)


def client(conn: sqlite3.Connection, transport: FakeTransport, max_calls: int = 5) -> LlmClient:
    return LlmClient(transport, LlmCallRepository(conn), max_calls)


def errors(conn: sqlite3.Connection) -> list[str | None]:
    return [row[0] for row in conn.execute("SELECT error FROM llm_calls ORDER BY call_id")]


def test_every_attempt_is_logged(connection: sqlite3.Connection) -> None:
    transport = FakeTransport(ErrorKind.TRANSIENT, None)
    assert client(connection, transport).complete(REQUEST) == {"n": 1}
    assert errors(connection) == ["transient: x", None]
    row = connection.execute("SELECT * FROM llm_calls WHERE error IS NULL").fetchone()
    assert (row["purpose"], row["items"], row["output_tokens"], row["cost_usd"]) == (
        "test",
        2,
        4,
        0.5,
    )


def test_second_transient_failure_gives_up(connection: sqlite3.Connection) -> None:
    transport = FakeTransport(ErrorKind.TRANSIENT, ErrorKind.TRANSIENT)
    with pytest.raises(LlmError):
        client(connection, transport).complete(REQUEST)
    assert len(errors(connection)) == 2


@pytest.mark.parametrize("kind", [ErrorKind.PERMANENT, ErrorKind.RATE_LIMIT])
def test_hopeless_failures_are_not_retried(connection: sqlite3.Connection, kind: ErrorKind) -> None:
    expected = RateLimitedError if kind is ErrorKind.RATE_LIMIT else LlmError
    with pytest.raises(expected):
        client(connection, FakeTransport(kind)).complete(REQUEST)
    assert len(errors(connection)) == 1


def test_budget_counts_retries(connection: sqlite3.Connection) -> None:
    transport = FakeTransport(ErrorKind.TRANSIENT, None, None)
    limited = client(connection, transport, max_calls=2)
    limited.complete(REQUEST)
    with pytest.raises(BudgetExhaustedError):
        limited.complete(REQUEST)
    assert len(errors(connection)) == 2
