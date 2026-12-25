"""Runs claude -p on the user's subscription, isolated from their own setup."""

import json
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
from rearview.llm.results import find_api_error, read_duration_ms, read_model, read_usage
from rearview.llm.types import (
    CallOutcome,
    ErrorKind,
    LlmError,
    LlmRequest,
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
    error = find_api_error(body)
    if error is None and not get_object(body, "structured_output"):
        error = LlmError(ErrorKind.TRANSIENT, "no structured output")
    return CallOutcome(
        session_id=session_id,
        model=read_model(body) or request.model,
        usage=read_usage(body),
        duration_ms=read_duration_ms(body),
        output=None if error else get_object(body, "structured_output"),
        error=error,
    )
