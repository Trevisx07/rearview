"""Opens the database with the settings every caller needs."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from rearview.storage.migrations import migrate


@contextmanager
def open_database(path: Path, busy_timeout_ms: int) -> Iterator[sqlite3.Connection]:
    """Create the database if needed, bring its schema up to date and close it afterwards."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # SQLite gives its WAL files the mode of the main file, so this protects all three.
    path.touch(mode=0o600)
    conn = sqlite3.connect(path, timeout=busy_timeout_ms / 1000, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA synchronous = NORMAL")
        migrate(conn)
        yield conn
    finally:
        conn.close()


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[None]:
    """Take the write lock up front so a busy database waits instead of failing midway."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
