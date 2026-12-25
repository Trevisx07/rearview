"""Runs claude -p on the user's subscription, isolated from their own setup."""

import json
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from rearview.config import INTERNAL_ENV
from rearview.jsontypes import JsonObject, get_object
from rearview.llm.types import (
    CallOutcome,
    ErrorKind,
    LlmError,
    LlmRequest,
    RateLimitedError,
    Usage,
)

_API_KEY_VARIABLES = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
# Set when we are started from inside a Claude Code session. The child is its own session.
_PARENT_SESSION_VARIABLES = (
    "CLAUDECODE",
    "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_MESSAGING_SOCKET",
    "CLAUDE_CODE_MESSAGING_TOKEN",
    "CLAUDE_CODE_SESSION_ID",
)
# Without setting sources there are no plugins, no hooks and no CLAUDE.md, not even one from a
# parent folder. The working directory alone does not prevent that.
_ISOLATION = (
    *("--setting-sources", ""),
    *("--settings", json.dumps({"disableAllHooks": True})),
    *("--tools", ""),
    "--strict-mcp-config",
    "--disable-slash-commands",
    "--no-session-persistence",
)
_LIMIT_TEXT = re.compile(r"\b(?:usage|session|weekly|rate|hourly)[ -]limit", re.IGNORECASE)
_TOO_MANY_REQUESTS = 429
_SERVER_ERROR = 500


@dataclass(frozen=True, slots=True)
class Completed:
    returncode: int
    stdout: str
    stderr: str


Execute = Callable[[list[str], str, Mapping[str, str], Path, float], Completed]


def run_process(
    argv: list[str], stdin: str, env: Mapping[str, str], folder: Path, timeout_s: float
) -> Completed:
    """Raises TimeoutError if the process takes too long and OSError if it cannot start."""
    executable = shutil.which(argv[0])
    if executable is None:
        raise FileNotFoundError(argv[0])
    try:
        result = subprocess.run(
            [executable, *argv[1:]],
            input=stdin,
            env=env,
            cwd=folder,
            timeout=timeout_s,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise TimeoutError from error
    return Completed(result.returncode, result.stdout, result.stderr)


class ClaudeCli:
    def __init__(
        self,
        scratch_dir: Path,
        env: Mapping[str, str],
        *,
        use_api_key: bool = False,
        timeout_s: float = 300,
        execute: Execute = run_process,
    ) -> None:
        self._scratch_dir = scratch_dir
        self._env = _child_env(env, use_api_key=use_api_key)
        self._timeout_s = timeout_s
        self._execute = execute

    def send(self, request: LlmRequest) -> CallOutcome:
        session_id = str(uuid.uuid4())
        self._scratch_dir.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        try:
            with tempfile.TemporaryDirectory(dir=self._scratch_dir) as folder:
                completed = self._execute(
                    _arguments(request, session_id),
                    request.prompt,
                    self._env,
                    Path(folder),
                    self._timeout_s,
                )
            body = json.loads(completed.stdout)
            if not isinstance(body, dict):
                raise ValueError
        except TimeoutError:
            error = LlmError(ErrorKind.TRANSIENT, f"no answer within {self._timeout_s:.0f} s")
        except OSError as problem:
            error = LlmError(ErrorKind.PERMANENT, f"cannot start claude: {type(problem).__name__}")
        except ValueError:
            error = LlmError(ErrorKind.TRANSIENT, "claude did not return JSON")
        else:
            return _read_body(body, request, session_id)
        elapsed_ms = int((time.monotonic() - started) * 1000)
        return CallOutcome(session_id, request.model, Usage(), elapsed_ms, error=error)


def _child_env(env: Mapping[str, str], *, use_api_key: bool) -> dict[str, str]:
    removed = _PARENT_SESSION_VARIABLES + (() if use_api_key else _API_KEY_VARIABLES)
    kept = {name: value for name, value in env.items() if name not in removed}
    return {**kept, INTERNAL_ENV: "1"}


def _arguments(request: LlmRequest, session_id: str) -> list[str]:
    arguments = ["claude", "-p", "--model", request.model, "--output-format", "json"]
    arguments += ["--json-schema", json.dumps(request.schema), "--session-id", session_id]
    if request.system_prompt is not None:
        arguments += ["--system-prompt", request.system_prompt]
    return [*arguments, *_ISOLATION]


def _read_body(body: JsonObject, request: LlmRequest, session_id: str) -> CallOutcome:
    usage = get_object(body, "usage")
    models = list(get_object(body, "modelUsage"))
    error = _find_error(body)
    return CallOutcome(
        session_id=session_id,
        model=models[0] if models else request.model,
        usage=Usage(
            input_tokens=_count(usage, "input_tokens"),
            cache_creation_tokens=_count(usage, "cache_creation_input_tokens"),
            cache_read_tokens=_count(usage, "cache_read_input_tokens"),
            output_tokens=_count(usage, "output_tokens"),
            cost_usd=_number(body, "total_cost_usd"),
        ),
        duration_ms=_count(body, "duration_ms"),
        output=None if error else get_object(body, "structured_output"),
        error=error,
    )


def _find_error(body: JsonObject) -> LlmError | None:
    """Trust is_error, not subtype: an API error can still say success."""
    if body.get("is_error"):
        status = _count(body, "api_error_status")
        if status == _TOO_MANY_REQUESTS or _LIMIT_TEXT.search(str(body.get("result", ""))):
            return RateLimitedError()
        kind = ErrorKind.TRANSIENT if status >= _SERVER_ERROR else ErrorKind.PERMANENT
        return LlmError(kind, f"API error {status or 'without a status'}")
    if not get_object(body, "structured_output"):
        return LlmError(ErrorKind.TRANSIENT, "no structured output")
    return None


def _count(source: JsonObject, key: str) -> int:
    return int(_number(source, key))


def _number(source: JsonObject, key: str) -> float:
    value = source.get(key)
    return value if isinstance(value, int | float) else 0
