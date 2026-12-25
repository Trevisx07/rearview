"""Throwaway git repositories with fixed commit dates."""

import os
import subprocess
from pathlib import Path

IDENTITY = [
    "-c",
    "user.name=Test",
    "-c",
    "user.email=test@example.com",
    "-c",
    "commit.gpgsign=false",
]


def git(folder: Path, *arguments: str, date: str | None = None) -> str:
    env = {"GIT_COMMITTER_DATE": date, "GIT_AUTHOR_DATE": date} if date else {}
    result = subprocess.run(
        ["git", *IDENTITY, "-C", str(folder), *arguments],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, **env},
    )
    return result.stdout.strip()


def make_repo(folder: Path, *dates: str) -> list[str]:
    """Create one commit per date on branch main and return their hashes."""
    folder.mkdir(parents=True, exist_ok=True)
    git(folder, "init", "-q", "-b", "main")
    hashes = []
    for number, date in enumerate(dates):
        (folder / "file.txt").write_text(str(number))
        git(folder, "add", "-A")
        git(folder, "commit", "-q", "-m", f"commit {number}", date=date)
        hashes.append(git(folder, "rev-parse", "HEAD"))
    return hashes
