"""Remembers which files hold our block."""

import sqlite3
from collections.abc import Sequence
from pathlib import Path

from rearview.clock import now_utc


class AppliedFiles:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def paths(self) -> Sequence[Path]:
        rows = self._conn.execute("SELECT path FROM applied_files ORDER BY path")
        return [Path(row[0]) for row in rows]

    def contains(self, path: Path) -> bool:
        return path in self.paths()

    def was_created(self, path: Path) -> bool:
        row = self._conn.execute(
            "SELECT was_created FROM applied_files WHERE path = ?", (str(path),)
        ).fetchone()
        return bool(row and row[0])

    def add(self, path: Path, *, was_created: bool) -> None:
        """The first entry wins: only then the file was free of our block."""
        self._conn.execute(
            """
            INSERT INTO applied_files VALUES (?, ?, ?)
            ON CONFLICT DO UPDATE SET applied_at = excluded.applied_at
            """,
            (str(path), int(was_created), now_utc()),
        )

    def remove(self, path: Path) -> None:
        self._conn.execute("DELETE FROM applied_files WHERE path = ?", (str(path),))
