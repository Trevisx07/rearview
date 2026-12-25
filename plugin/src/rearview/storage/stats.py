"""Read-only counts for the status command."""

import sqlite3
from dataclasses import dataclass

Counts = tuple[tuple[str, int], ...]


@dataclass(frozen=True, slots=True)
class Stats:
    sessions: int
    events: int
    truncated: int
    by_source: Counts
    by_kind: Counts
    by_project: Counts
    size_bytes: int


def read_stats(conn: sqlite3.Connection) -> Stats:
    return Stats(
        sessions=_scalar(conn, "SELECT count(*) FROM sessions"),
        events=_scalar(conn, "SELECT count(*) FROM events"),
        truncated=_scalar(conn, "SELECT count(*) FROM events WHERE truncated = 1"),
        by_source=_counts(conn, "SELECT source, count(*) FROM events GROUP BY 1 ORDER BY 2 DESC"),
        by_kind=_counts(conn, "SELECT kind, count(*) FROM events GROUP BY 1 ORDER BY 2 DESC"),
        by_project=_counts(
            conn,
            "SELECT project, count(*) FROM events JOIN sessions USING (session_id)"
            " GROUP BY 1 ORDER BY 2 DESC, 1",
        ),
        size_bytes=_scalar(conn, "PRAGMA page_count") * _scalar(conn, "PRAGMA page_size"),
    )


def _scalar(conn: sqlite3.Connection, query: str) -> int:
    return int(conn.execute(query).fetchone()[0])


def _counts(conn: sqlite3.Connection, query: str) -> Counts:
    return tuple((str(name), int(count)) for name, count in conn.execute(query))
