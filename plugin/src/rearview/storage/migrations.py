"""Applies numbered SQL files from the schema folder, tracked by PRAGMA user_version."""

import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

_SCHEMA_DIR = Path(__file__).parent / "schema"


class SchemaError(Exception):
    """The database was created by a newer version of this package."""


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    path: Path


def available_migrations() -> list[Migration]:
    return [
        Migration(version=int(path.name.split("_", 1)[0]), path=path)
        for path in sorted(_SCHEMA_DIR.glob("*.sql"))
    ]


def migrate(conn: sqlite3.Connection) -> None:
    migrations = available_migrations()
    latest = migrations[-1].version
    current = _version(conn)
    if current > latest:
        raise SchemaError(f"Database schema {current} is newer than supported schema {latest}")
    if current == latest:
        return
    if current == 0:
        conn.execute("PRAGMA journal_mode = WAL")
    for migration in migrations:
        _apply(conn, migration)


def _apply(conn: sqlite3.Connection, migration: Migration) -> None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        # Checked again under the lock, because several hooks can open a new database at once.
        if _version(conn) < migration.version:
            for statement in _statements(migration.path.read_text(encoding="utf-8")):
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {migration.version}")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _statements(script: str) -> Iterator[str]:
    # executescript commits first, which would break the surrounding transaction.
    pending = ""
    for line in script.splitlines(keepends=True):
        pending += line
        if sqlite3.complete_statement(pending):
            yield pending
            pending = ""
