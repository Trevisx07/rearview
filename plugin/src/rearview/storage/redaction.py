"""Applies newer redaction rules to text that is already stored."""

import hashlib
import json
import sqlite3
from collections.abc import Callable

from rearview.redact import REDACTION_VERSION, redact_text
from rearview.storage.connection import transaction

_VERDICT_TEXTS = ("what_agent_did", "what_user_wanted", "canonical_rule")

RebuildWindows = Callable[[str], dict[str, str]]


def window_hash(window: str) -> str:
    return hashlib.sha256(window.encode("utf-8", "replace")).hexdigest()


def refresh_redaction(conn: sqlite3.Connection, rebuild_windows: RebuildWindows) -> int:
    """Redact events, windows and verdicts again if the rules are newer. Returns changed events.

    rebuild_windows takes a session id and returns the window of each candidate. A window that
    changes only because of redaction keeps its verdict and its label.
    """
    row = conn.execute("SELECT max(version) FROM redaction_state").fetchone()
    if row[0] is not None and row[0] >= REDACTION_VERSION:
        return 0
    # Otherwise the old text would stay readable in freed parts of the file.
    conn.execute("PRAGMA secure_delete = ON")
    with transaction(conn):
        changed = _redact_events(conn)
        # A window joins several events, so it can need redaction even if no event does.
        rows = conn.execute("SELECT DISTINCT session_id FROM candidates").fetchall()
        for (session_id,) in rows:
            _replace_windows(conn, session_id, rebuild_windows(session_id))
        _redact_verdicts(conn)
        conn.execute("DELETE FROM redaction_state")
        conn.execute("INSERT INTO redaction_state VALUES (?)", (REDACTION_VERSION,))
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return changed


def _redact_events(conn: sqlite3.Connection) -> int:
    changed = 0
    for row_id, stored in conn.execute("SELECT id, payload FROM events").fetchall():
        fields = json.loads(stored)
        clean = {name: redact_text(text) for name, text in fields.items()}
        if clean != fields:
            payload = json.dumps(clean, ensure_ascii=False)
            conn.execute("UPDATE events SET payload = ? WHERE id = ?", (payload, row_id))
            changed += 1
    return changed


def _replace_windows(conn: sqlite3.Connection, session_id: str, windows: dict[str, str]) -> None:
    rows = conn.execute(
        "SELECT candidate_id, window, window_hash FROM candidates WHERE session_id = ?",
        (session_id,),
    ).fetchall()
    for candidate_id, old_window, old_hash in rows:
        window = redact_text(windows.get(candidate_id, old_window))
        new_hash = window_hash(window)
        if new_hash == old_hash:
            continue
        conn.execute(
            "UPDATE candidates SET window = ?, window_hash = ? WHERE candidate_id = ?",
            (window, new_hash, candidate_id),
        )
        conn.execute(
            "UPDATE OR IGNORE verdicts SET window_hash = ? WHERE window_hash = ?",
            (new_hash, old_hash),
        )


def _redact_verdicts(conn: sqlite3.Connection) -> None:
    for name in _VERDICT_TEXTS:
        for row_id, text in conn.execute(f"SELECT rowid, {name} FROM verdicts").fetchall():
            clean = redact_text(text)
            if clean != text:
                conn.execute(f"UPDATE verdicts SET {name} = ? WHERE rowid = ?", (clean, row_id))
