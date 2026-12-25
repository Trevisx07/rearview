"""Finds transcript files and the project each one belongs to."""

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from itertools import islice
from pathlib import Path

from rearview.jsontypes import get_str

# The start folder shows up early. Reading further would mean loading whole transcripts twice.
_PROJECT_SCAN_LINES = 200


@dataclass(frozen=True, slots=True)
class Transcript:
    path: Path
    project: str


def discover(
    projects_dir: Path, project: str | None = None, since: str | None = None
) -> Iterator[Transcript]:
    """Yield transcripts in a stable order, optionally for one project or recent files only."""
    wanted_folder = project_folder_name(project) if project else None
    oldest = datetime.fromisoformat(since).timestamp() if since else None
    # Shallow files first: a session must be stored before the subagents that belong to it,
    # because the first file seen decides the project of the session.
    paths = projects_dir.glob("*/**/*.jsonl")
    for path in sorted(paths, key=lambda path: (len(path.parts), path)):
        folder = path.relative_to(projects_dir).parts[0]
        if wanted_folder and folder != wanted_folder:
            continue
        if oldest and path.stat().st_mtime < oldest:
            continue
        yield Transcript(path=path, project=_find_project(path, folder))


def project_folder_name(project: str) -> str:
    """Claude Code names a project folder after its path, with other characters as hyphens."""
    return re.sub(r"[^A-Za-z0-9]", "-", project)


def _find_project(path: Path, folder: str) -> str:
    """Folder names are lossy, so look for the working directory that encodes to this one."""
    first_cwd: str | None = None
    with path.open("rb") as file:
        for line in islice(file, _PROJECT_SCAN_LINES):
            try:
                record = json.loads(line)
            except ValueError:
                continue
            cwd = get_str(record, "cwd") if isinstance(record, dict) else None
            if cwd and project_folder_name(cwd) == folder:
                return cwd
            first_cwd = first_cwd or cwd
    return first_cwd or folder
