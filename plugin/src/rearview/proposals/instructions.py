"""Reads the instruction files that already apply to a project. Never writes."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from rearview.redact import redact_text

_NAMES = ("CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md", "AGENTS.md")
_MAX_CHARS = 12_000


@dataclass(frozen=True, slots=True)
class InstructionFile:
    path: str
    text: str

    def find_line(self, quote: str) -> str:
        """Return the line that contains the quote, or nothing if the file does not say it."""
        wanted = " ".join(quote.split()).strip("-*# ")
        if not wanted:
            return ""
        lines = (" ".join(line.split()) for line in self.text.splitlines())
        return next((line for line in lines if wanted in line), "")


def read_instructions(project: str, user_dir: Path) -> Sequence[InstructionFile]:
    """The project's own files, those of its parent folders, and the user's."""
    folder = Path(project)
    paths = [parent / name for parent in (folder, *folder.parents) for name in _NAMES]
    found = {}
    for path in [*paths, user_dir / "CLAUDE.md"]:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        found[str(path)] = InstructionFile(str(path), redact_text(text)[:_MAX_CHARS])
    return list(found.values())
