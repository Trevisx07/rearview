"""Checks the environment and says how to fix what is wrong. Never changes anything."""

import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from rearview import config
from rearview.replay.git import GitError, git
from rearview.storage.connection import open_database
from rearview.storage.migrations import SchemaError

_MIN_PYTHON = (3, 11)
# The Interrupt hook event first shipped in this version.
_MIN_CLAUDE = (2, 1, 335)


@dataclass(frozen=True, slots=True)
class Check:
    """One finding. fix is empty when all is well."""

    name: str
    detail: str
    fix: str = ""


@dataclass(frozen=True, slots=True)
class Tools:
    """How to ask for the version of a command. Returns None if it is not installed."""

    version_of: Callable[[str], str | None]


def installed_version(name: str) -> str | None:
    executable = shutil.which(name)
    if executable is None:
        return None
    try:
        result = subprocess.run(
            [executable, "--version"], capture_output=True, text=True, timeout=20, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() or None


def run_checks(env: Mapping[str, str], tools: Tools, project: Path) -> list[Check]:
    checks = [
        _python(),
        _tool(tools, "uv", "Install uv from https://docs.astral.sh/uv. The hooks start with it."),
        _tool(tools, "git", "Install git. Replay needs it to restore past commits."),
        _claude(tools),
        _transcripts(env),
        _internal_flag(env),
        _replay_level(project),
    ]
    try:
        home = config.resolve_home(env)
    except config.ConfigError as error:
        return [*checks, Check("data directory", "not found", str(error))]
    return [*checks, _data_directory(home), _database(home), _capture(home)]


def _python() -> Check:
    version = ".".join(str(part) for part in sys.version_info[:3])
    if sys.version_info[:2] >= _MIN_PYTHON:
        return Check("python", version)
    return Check("python", version, "Run uv python install 3.13.")


def _tool(tools: Tools, name: str, fix: str) -> Check:
    version = tools.version_of(name)
    return Check(name, version) if version else Check(name, "not found on PATH", fix)


def _claude(tools: Tools) -> Check:
    check = _tool(tools, "claude", "Install Claude Code and make sure claude is on PATH.")
    numbers = re.search(r"(\d+)\.(\d+)\.(\d+)", check.detail)
    if check.fix or numbers is None:
        return check
    if tuple(int(part) for part in numbers.groups()) >= _MIN_CLAUDE:
        return check
    wanted = ".".join(str(part) for part in _MIN_CLAUDE)
    return Check("claude", check.detail, f"Run claude update. Interrupts need {wanted} or later.")


def _transcripts(env: Mapping[str, str]) -> Check:
    folder = config.claude_config_dir(env) / "projects"
    if folder.is_dir():
        return Check("transcripts", str(folder))
    fix = f"Use Claude Code once, or set {config.CLAUDE_CONFIG_ENV} if your config lives elsewhere."
    return Check("transcripts", f"{folder} does not exist", fix)


def _internal_flag(env: Mapping[str, str]) -> Check:
    if env.get(config.INTERNAL_ENV) != "1":
        return Check("capture guard", "off, sessions from this shell are captured")
    return Check(
        "capture guard",
        f"{config.INTERNAL_ENV}=1 stops all capture from this shell",
        f"Unset {config.INTERNAL_ENV}.",
    )


def _replay_level(project: Path) -> Check:
    """Mistakes made outside git can only be replayed with rebuilt files, or none."""
    name = "replay"
    fix = f"Run git init in {project} and commit your files, so that mistakes replay exactly."
    try:
        root = Path(git(project, "rev-parse", "--show-toplevel").rstrip("\n"))
        if not git(project, "ls-files", "--", "."):
            detail = f"{project} has no files in git"
            if root != project.resolve():
                detail = f"{project} lies untracked inside the repository {root}"
            return Check(name, f"{detail}. Level A is not possible", fix)
        git(project, "rev-parse", "--verify", "--quiet", "HEAD")
    except GitError:
        return Check(name, f"{project} is not in git or has no commit. No level A replays", fix)
    return Check(name, f"{project} is in git, new mistakes can be replayed at level A")


def _data_directory(home: Path) -> Check:
    existing = next(folder for folder in (home, *home.parents) if folder.exists())
    if existing.is_dir() and os.access(existing, os.W_OK):
        return Check("data directory", str(home))
    fix = f"Make {existing} writable, or set {config.HOME_ENV} to another folder."
    return Check("data directory", f"{existing} is not writable", fix)


def _database(home: Path) -> Check:
    path = home / config.DATABASE_NAME
    if not path.exists():
        return Check("database", "not created yet", f"Run {config.PRODUCT_NAME} init.")
    try:
        with open_database(path, config.CLI_BUSY_TIMEOUT_MS) as conn:
            result = str(conn.execute("PRAGMA quick_check").fetchone()[0])
    except SchemaError as error:
        return Check("database", str(error), "Update the plugin.")
    if result == "ok":
        return Check("database", str(path))
    return Check("database", result, f"Move {path} away, then run init and backfill again.")


def _capture(home: Path) -> Check:
    log = home / config.ERROR_LOG_NAME
    failures = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    if not failures:
        return Check("capture", "no failures logged")
    fix = f"Read {log}, run backfill to recover missed events, then delete the log."
    return Check("capture", f"{len(failures)} failures, last: {failures[-1]}", fix)
