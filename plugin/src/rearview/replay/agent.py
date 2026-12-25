"""Runs the real Claude Code in a workspace, with everything but reading and editing denied."""

import json
import shutil
import signal
import subprocess
import sys
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from threading import Timer

from rearview.actions import ActionLog
from rearview.config import INTERNAL_ENV
from rearview.llm import ErrorKind, LlmError, Usage
from rearview.replay.stream import StreamReader, read_loaded_files
from rearview.replay.types import AgentRun, Stop, Workspace

_TOOLS = "Bash,Read,Edit,Write,Glob,Grep"
# In dontAsk mode everything that would prompt is denied: writes outside the folder, shell
# commands that change something, and the network. Reading commands need no permission.
_ISOLATION = (
    *("--output-format", "stream-json", "--verbose"),
    *("--permission-mode", "dontAsk"),
    *("--tools", _TOOLS),
    *("--allowedTools", "Edit(./**)", "Write(./**)"),
    *("--setting-sources", "project"),
    "--strict-mcp-config",
    "--disable-slash-commands",
    "--no-session-persistence",
)
_KEPT_VARIABLES = frozenset(
    {
        *("PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR"),
        *("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR"),
        *("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy"),
        *("NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE", "SSL_CERT_DIR"),
    }
)
_API_VARIABLES = frozenset({"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"})
_INSTRUCTION_FILES = (
    "CLAUDE.md",
    "CLAUDE.local.md",
    "AGENTS.md",
    ".claude/CLAUDE.md",
    ".claude/rules/**",
)
_APPEND_INPUT = (
    "import sys; text = ' '.join(sys.stdin.read().split()); "
    "open(sys.argv[1], 'a', encoding='utf-8').write(text + chr(10))"
)
_SECONDS_TO_END = 20


@dataclass(frozen=True, slots=True)
class RunLimits:
    max_turns: int
    timeout_s: float
    budget_usd: float


class ClaudeAgent:
    def __init__(
        self, env: Mapping[str, str], model: str, limits: RunLimits, *, use_api_key: bool = False
    ) -> None:
        self._env = child_environment(env, use_api_key=use_api_key)
        self._model = model
        self._limits = limits

    def run(
        self, workspace: Workspace, prompt: str, is_decided: Callable[[ActionLog], bool]
    ) -> AgentRun:
        session_id = str(uuid.uuid4())
        reader = StreamReader()
        try:
            self._follow(workspace, prompt, session_id, reader, is_decided)
        except OSError as problem:
            error = LlmError(ErrorKind.PERMANENT, f"cannot start claude: {type(problem).__name__}")
            return AgentRun(session_id, self._model, Usage(), 0, reader.log, Stop.FAILED, (), error)
        return AgentRun(
            session_id=session_id,
            model=reader.model or self._model,
            usage=reader.usage,
            duration_ms=reader.duration_ms,
            log=reader.log,
            stop=reader.stop,
            loaded=read_loaded_files(workspace.loaded_log),
            error=reader.error,
        )

    def _follow(
        self,
        workspace: Workspace,
        prompt: str,
        session_id: str,
        reader: StreamReader,
        is_decided: Callable[[ActionLog], bool],
    ) -> None:
        executable = shutil.which("claude", path=self._env.get("PATH"))
        if executable is None:
            raise FileNotFoundError("claude")
        with subprocess.Popen(
            [executable, *self._arguments(workspace, session_id)],
            cwd=workspace.folder,
            env=self._env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
        ) as process:
            assert process.stdin and process.stdout
            timers = [Timer(self._limits.timeout_s + _SECONDS_TO_END, process.kill)]

            def interrupt(reason: Stop) -> None:
                if reader.interrupted_as is None:
                    reader.interrupted_as = reason
                    # Unlike a termination, an interrupt still reports the tokens that were used.
                    process.send_signal(signal.SIGINT)

            timers.append(Timer(self._limits.timeout_s, interrupt, [Stop.LIMIT]))
            for timer in timers:
                timer.start()
            try:
                process.stdin.write(prompt)
                process.stdin.close()
                for line in process.stdout:
                    reader.feed(line)
                    log = reader.log
                    if not log.finished and reader.interrupted_as is None and is_decided(log):
                        interrupt(Stop.DECIDED)
            finally:
                for timer in timers:
                    timer.cancel()

    def _arguments(self, workspace: Workspace, session_id: str) -> list[str]:
        limits = self._limits
        return [
            "-p",
            *("--model", self._model, "--session-id", session_id),
            *("--max-turns", str(limits.max_turns), "--max-budget-usd", str(limits.budget_usd)),
            *_ISOLATION,
            *("--settings", json.dumps(_settings(workspace))),
        ]


def child_environment(env: Mapping[str, str], *, use_api_key: bool) -> dict[str, str]:
    """Pass on only what Claude Code needs, so that no other secret is within reach."""
    names = _KEPT_VARIABLES | (_API_VARIABLES if use_api_key else frozenset())
    return {
        **{name: value for name, value in env.items() if name in names},
        INTERNAL_ENV: "1",
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    }


def _settings(workspace: Workspace) -> dict[str, object]:
    """Hide instructions from folders above the copy, and log what is loaded.

    The log hook is ours. The user's hooks and plugins are out because their settings are not
    a source, and those of the repository were deleted from the copy.
    """
    command = [sys.executable, "-I", "-S", "-c", _APPEND_INPUT, str(workspace.loaded_log)]
    hook = {"type": "command", "command": command[0], "args": command[1:]}
    return {
        "claudeMdExcludes": [
            str(folder / name) for folder in workspace.root.parents for name in _INSTRUCTION_FILES
        ],
        "hooks": {"InstructionsLoaded": [{"hooks": [hook]}]},
    }


def find_invalidity(run: AgentRun, workspace: Workspace) -> str:
    """Say why a run proves nothing. An invalid run is repeated, never counted as a failure."""
    if run.error:
        return str(run.error)
    root = workspace.root.resolve()
    loaded = [path.resolve() for path in run.loaded]
    if any(not path.is_relative_to(root) for path in loaded):
        return "instructions from outside the copy were loaded"
    if workspace.rule_file and Path(workspace.rule_file).resolve() not in loaded:
        return "the rule was not loaded"
    return ""
