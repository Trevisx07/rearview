"""Runs git without the user's configuration, and without writing to a source repository."""

import os
import subprocess
from pathlib import Path

_TIMEOUT_S = 120
_ENVIRONMENT = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_NO_LAZY_FETCH": "1",
    "GIT_LFS_SKIP_SMUDGE": "1",
}


class GitError(Exception):
    pass


def git(folder: Path, *arguments: str) -> str:
    """Return the output. Raises GitError if git fails, is missing or takes too long."""
    # Variables such as GIT_DIR would point git at another repository.
    inherited = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    try:
        result = subprocess.run(
            ["git", "-c", f"core.hooksPath={os.devnull}", "-C", str(folder), *arguments],
            env={**inherited, **_ENVIRONMENT},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="surrogateescape",
            timeout=_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise GitError(f"git {arguments[0]}: {type(error).__name__}") from error
    if result.returncode != 0:
        raise GitError(f"git {arguments[0]} failed: {result.stderr.strip()[:200]}")
    return result.stdout
