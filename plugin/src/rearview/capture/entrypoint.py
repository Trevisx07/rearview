"""Reads one hook event from stdin and stores it."""

import json
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import BinaryIO

from rearview import config
from rearview.capture.normalize import event_from_hook
from rearview.clock import now_utc
from rearview.models import Event, EventKind
from rearview.storage.connection import open_database
from rearview.storage.events import EventRepository

_KINDS_WITH_GIT_STATE = (EventKind.SESSION_STARTED, EventKind.USER_PROMPT)


def run(stdin: BinaryIO, env: Mapping[str, str]) -> None:
    """Never raises, never prints. Failures go to a small log that doctor reads."""
    try:
        home = config.resolve_home(env)
    except config.ConfigError:
        return
    try:
        _capture(stdin, env, home)
    except Exception as error:
        _log_failure(home, error)


def _capture(stdin: BinaryIO, env: Mapping[str, str], home: Path) -> None:
    payload = json.loads(stdin.read())
    if not isinstance(payload, dict):
        raise TypeError("hook payload is not an object")
    event = event_from_hook(payload, project=env.get(config.PROJECT_DIR_ENV), now=now_utc())
    if event is None:
        return
    with open_database(home / config.DATABASE_NAME, config.HOOK_BUSY_TIMEOUT_MS) as conn:
        EventRepository(conn).record([event])
        # Stored after the event, so a slow repository can never cost the event itself.
        if event.kind in _KINDS_WITH_GIT_STATE:
            _record_git_state(conn, event)


def _record_git_state(conn: sqlite3.Connection, event: Event) -> None:
    # Imported here because tool events are the most frequent and never need git.
    from rearview.git_state import read_git_state  # noqa: PLC0415
    from rearview.storage.git_snapshots import GitSnapshotRepository  # noqa: PLC0415

    state = read_git_state(Path(event.cwd), config.GIT_TIMEOUT_S)
    if state is not None:
        GitSnapshotRepository(conn).record(event.session_id, event.occurred_at, state)


def _log_failure(home: Path, error: Exception) -> None:
    """Record the error type and place only. The message could quote session content."""
    trace = error.__traceback__
    while trace is not None and trace.tb_next is not None:
        trace = trace.tb_next
    place = f"{Path(trace.tb_frame.f_code.co_filename).name}:{trace.tb_lineno}" if trace else "-"
    log = home / config.ERROR_LOG_NAME
    try:
        if log.exists() and log.stat().st_size >= config.MAX_ERROR_LOG_BYTES:
            return
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as file:
            file.write(f"{now_utc()} {type(error).__name__} {place}\n")
    except OSError:
        # The data directory itself is unusable, so there is nowhere left to report.
        return
