"""Changes one file with a preview, a backup and an atomic write."""

import difflib
import hashlib
import os
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from rearview.clock import now_utc


class FileChangedError(Exception):
    """Someone else changed the file after the preview."""


@dataclass(frozen=True, slots=True)
class FileChange:
    """before and after are None if the file does not exist or should not."""

    path: Path
    before: str | None
    after: str | None

    @property
    def is_needed(self) -> bool:
        return self.before != self.after

    def diff(self) -> str:
        old, new = (
            os.devnull if text is None else str(self.path) for text in (self.before, self.after)
        )
        before, after = ((text or "").splitlines() for text in (self.before, self.after))
        return "\n".join(difflib.unified_diff(before, after, old, new, lineterm=""))


def plan_change(
    path: Path, edit: Callable[[str], str], *, delete_if_empty: bool = False
) -> FileChange:
    """Preview an edit. A missing file counts as empty."""
    # The target may be a link. Writing to the link itself would replace it with a copy.
    path = path.resolve()
    before = _read(path)
    after: str | None = edit(before or "")
    if not after and (before is None or delete_if_empty):
        after = None
    return FileChange(path, before, after)


def write_change(change: FileChange, backups: Path) -> Path | None:
    """Apply a previewed change and return the backup, if there was a file to save."""
    if _read(change.path) != change.before:
        raise FileChangedError(f"{change.path} changed in the meantime. Nothing was written.")
    backup = None if change.before is None else _back_up(change.path, backups)
    if change.after is None:
        change.path.unlink(missing_ok=True)
        return backup
    handle, name = tempfile.mkstemp(dir=change.path.parent, prefix=f".{change.path.name}.")
    temporary = Path(name)
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(change.after.encode())
        if change.before is None:
            temporary.chmod(0o644)
        else:
            shutil.copymode(change.path, temporary)
        temporary.replace(change.path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return backup


def _back_up(path: Path, backups: Path) -> Path:
    backups.mkdir(mode=0o700, parents=True, exist_ok=True)
    place = hashlib.sha256(str(path).encode()).hexdigest()[:8]
    stamp = now_utc().replace(":", "").replace(".", "")
    target = backups / f"{stamp}-{place}-{path.name}"
    shutil.copy2(path, target)
    return target


def _read(path: Path) -> str | None:
    """Decode without touching line endings, so that an unchanged part stays the same."""
    try:
        return path.read_bytes().decode()
    except FileNotFoundError:
        return None
