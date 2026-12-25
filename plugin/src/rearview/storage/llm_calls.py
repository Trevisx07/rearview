"""The log of every model call this tool makes."""

import sqlite3


def internal_session_ids(conn: sqlite3.Connection) -> frozenset[str]:
    """Sessions this tool started itself. They are never treated as user history."""
    return frozenset(row[0] for row in conn.execute("SELECT session_id FROM llm_calls"))
