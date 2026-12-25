"""Lays out the synthetic demo: a small project, invented transcripts, a database of its own."""

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from rearview import config
from rearview.backfill.discovery import project_folder_name

_EXAMPLE = config.PLUGIN_ROOT / "examples" / "paper-shop"
_PLACEHOLDER = "{{PROJECT}}"
# Before the first session, so that backfill can tell which commit each one started from.
_COMMIT_DATE = "2026-11-01T08:00:00Z"
_MARKER_TEXT = "This folder holds synthetic demo data. Nothing in it comes from your history.\n"


class DemoError(Exception):
    """The demo cannot be set up."""


@dataclass(frozen=True, slots=True)
class DemoPlaces:
    """The database sits beside the project, since sessions inside the data folder are skipped."""

    root: Path

    @property
    def home(self) -> Path:
        return self.root / "data"

    @property
    def project(self) -> Path:
        return self.root / "paper-shop"


def demo_places(home: Path) -> DemoPlaces:
    return DemoPlaces((home / config.DEMO_DIR_NAME).resolve())


def prepare_demo(home: Path) -> DemoPlaces:
    """Create what is missing. An existing demo keeps its results."""
    if not _EXAMPLE.is_dir():
        raise DemoError(f"The example data is missing: {_EXAMPLE}")
    places = demo_places(home)
    places.home.mkdir(parents=True, exist_ok=True)
    (places.home / config.SYNTHETIC_MARKER).write_text(_MARKER_TEXT, encoding="utf-8")
    settings = home / config.SETTINGS_NAME
    if settings.exists():
        shutil.copyfile(settings, places.home / config.SETTINGS_NAME)
    if not (places.project / ".git").exists():
        shutil.copytree(_EXAMPLE / "project", places.project, dirs_exist_ok=True)
        _commit(places.project)
    history = config.history_dir(places.home, {}) / "projects"
    _write_sessions(history / project_folder_name(str(places.project)), places.project)
    return places


def _write_sessions(folder: Path, project: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    # Encoded as inside a JSON string, in case the path holds a quote or a backslash.
    path = json.dumps(str(project))[1:-1]
    for source in sorted((_EXAMPLE / "sessions").glob("*.jsonl")):
        text = source.read_text(encoding="utf-8").replace(_PLACEHOLDER, path)
        (folder / source.name).write_text(text, encoding="utf-8")


def _commit(project: Path) -> None:
    """One commit with a fixed author and date. The user's git settings and hooks stay out."""
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    env |= {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    env |= {f"GIT_{who}_DATE": _COMMIT_DATE for who in ("AUTHOR", "COMMITTER")}
    env |= {f"GIT_{who}_NAME": "Demo" for who in ("AUTHOR", "COMMITTER")}
    env |= {f"GIT_{who}_EMAIL": "demo@example.invalid" for who in ("AUTHOR", "COMMITTER")}
    for arguments in (
        ("init", "--quiet", "--initial-branch=main"),
        ("add", "--all"),
        ("commit", "--quiet", "--message", "Add the paper shop"),
    ):
        try:
            subprocess.run(
                ["git", *arguments], cwd=project, env=env, check=True, capture_output=True
            )
        except (OSError, subprocess.CalledProcessError) as error:
            raise DemoError(f"git could not set up the demo project: {error}") from error
