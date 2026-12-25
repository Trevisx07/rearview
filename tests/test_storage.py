import multiprocessing
import sqlite3
import stat
import sys
from multiprocessing.synchronize import Event
from pathlib import Path

import pytest

from factories import PROJECT, make_event, make_prompt, make_tool
from rearview.config import CLI_BUSY_TIMEOUT_MS
from rearview.models import EventKind, Source
from rearview.storage.connection import open_database
from rearview.storage.events import EventRepository, WriteResult
from rearview.storage.migrations import SchemaError, available_migrations
from rearview.storage.stats import read_stats

HOOK, TRANSCRIPT = Source.HOOK, Source.TRANSCRIPT


def rows(conn: sqlite3.Connection, columns: str, table: str = "events") -> list[tuple[object, ...]]:
    return [tuple(row) for row in conn.execute(f"SELECT {columns} FROM {table} ORDER BY id")]


def test_new_database_is_wal_and_fully_migrated(connection: sqlite3.Connection) -> None:
    assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    assert version == available_migrations()[-1].version


def test_migrations_are_numbered_without_gaps() -> None:
    versions = [migration.version for migration in available_migrations()]
    assert versions == list(range(1, len(versions) + 1))


def test_newer_schema_is_refused(database_path: Path) -> None:
    with open_database(database_path, CLI_BUSY_TIMEOUT_MS) as conn:
        conn.execute("PRAGMA user_version = 999")
    with (
        pytest.raises(SchemaError, match="999"),
        open_database(database_path, CLI_BUSY_TIMEOUT_MS),
    ):
        pass


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_data_directory_is_private(connection: sqlite3.Connection, database_path: Path) -> None:
    connection.execute("SELECT 1")
    assert stat.S_IMODE(database_path.parent.stat().st_mode) == 0o700


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_database_file_is_private_in_a_shared_folder(tmp_path: Path) -> None:
    path = tmp_path / "test.db"
    with open_database(path, CLI_BUSY_TIMEOUT_MS) as conn:
        EventRepository(conn).record([make_event()])
        files = [file for file in tmp_path.iterdir() if file.name.startswith("test.db")]
        assert len(files) == 3
        assert {stat.S_IMODE(file.stat().st_mode) for file in files} == {0o600}


def write_one(path: Path, number: int, start: Event) -> None:
    start.wait()
    with open_database(path, CLI_BUSY_TIMEOUT_MS) as conn:
        event = make_event(record_id=f"r{number}", moment_key=f"m{number}", source=HOOK)
        EventRepository(conn).record([event])


def test_concurrent_first_writes_all_land(database_path: Path) -> None:
    context = multiprocessing.get_context("spawn")
    start = context.Event()
    workers = [context.Process(target=write_one, args=(database_path, n, start)) for n in range(8)]
    for worker in workers:
        worker.start()
    start.set()
    for worker in workers:
        worker.join()
    assert [worker.exitcode for worker in workers] == [0] * 8
    with open_database(database_path, CLI_BUSY_TIMEOUT_MS) as conn:
        assert conn.execute("SELECT count(*) FROM events").fetchone()[0] == 8


def test_recording_twice_changes_nothing(connection: sqlite3.Connection) -> None:
    repository = EventRepository(connection)
    events = [make_event(), make_tool(TRANSCRIPT, "t1", EventKind.TOOL_FAILED)]
    assert repository.record(events) == WriteResult(added=2)
    before = rows(connection, "*")
    assert repository.record(events) == WriteResult(known=2)
    assert rows(connection, "*") == before


def test_transcript_row_replaces_the_live_row(connection: sqlite3.Connection) -> None:
    repository = EventRepository(connection)
    repository.record([make_prompt(HOOK, "h1", "p1")])
    result = repository.record([make_prompt(TRANSCRIPT, "u1", "p1")])
    assert result == WriteResult(added=1, replaced=1)
    assert rows(connection, "record_id, source") == [("u1", "transcript")]


def test_late_live_row_is_ignored_once_the_transcript_is_known(
    connection: sqlite3.Connection,
) -> None:
    repository = EventRepository(connection)
    repository.record([make_prompt(TRANSCRIPT, "u1", "p1")])
    assert repository.record([make_prompt(HOOK, "h1", "p1")]) == WriteResult(known=1)
    assert rows(connection, "record_id") == [("u1",)]


def test_background_session_may_reuse_a_prompt_id(connection: sqlite3.Connection) -> None:
    repository = EventRepository(connection)
    for source, names in ((HOOK, ("h1", "h2")), (TRANSCRIPT, ("u1", "u2"))):
        repository.record([make_prompt(source, name, "p1") for name in names])
    assert rows(connection, "record_id") == [("u1",), ("u2",)]


def test_resumed_copy_without_prompt_id_still_replaces_the_live_row(
    connection: sqlite3.Connection,
) -> None:
    repository = EventRepository(connection)
    repository.record([make_prompt(HOOK, "h1", "p1")])
    repository.record([make_prompt(TRANSCRIPT, "u1", None)])
    repository.record([make_prompt(TRANSCRIPT, "u1", "p1")])
    assert rows(connection, "record_id, prompt_id") == [("u1", "p1")]
    assert repository.record([make_prompt(TRANSCRIPT, "u1", None)]) == WriteResult(known=1)
    assert rows(connection, "record_id, prompt_id") == [("u1", "p1")]


def test_one_tool_call_is_one_row_across_sources(connection: sqlite3.Connection) -> None:
    repository = EventRepository(connection)
    repository.record([make_tool(HOOK, "t1", EventKind.TOOL_SUCCEEDED)])
    repository.record([make_tool(TRANSCRIPT, "t1", EventKind.TOOL_SUCCEEDED)])
    assert rows(connection, "source, tool_use_id") == [("transcript", "t1")]


def test_answered_permission_request_is_not_a_second_moment(
    connection: sqlite3.Connection,
) -> None:
    repository = EventRepository(connection)
    call = {"tool_name": "Bash", "input_hash": "abc"}
    request = make_event(
        source=HOOK,
        record_id="h1",
        moment_key="permission:1",
        kind=EventKind.PERMISSION_REQUESTED,
        **call,
    )
    repository.record([request])
    assert rows(connection, "kind", "moments") == [("permission_requested",)]
    denied = make_tool(
        TRANSCRIPT, "t1", EventKind.TOOL_DENIED, occurred_at="2026-12-01T10:00:09.000Z", **call
    )
    repository.record([denied])
    assert rows(connection, "kind", "moments") == [("tool_denied",)]
    assert len(rows(connection, "kind")) == 2


def test_sessions_we_started_are_not_moments(connection: sqlite3.Connection) -> None:
    EventRepository(connection).record([make_event()])
    connection.execute(
        "INSERT INTO llm_calls VALUES (1, 'session-1', '', 'judge', 'm', 'v', 1, 0,0,0,0,0,0, NULL)"
    )
    assert rows(connection, "kind", "moments") == []


def test_session_span_covers_all_its_events(connection: sqlite3.Connection) -> None:
    repository = EventRepository(connection)
    times = ("2026-12-01T10:00:00.000Z", "2026-12-01T09:00:00.000Z", "2026-12-01T11:00:00.000Z")
    repository.record(
        [make_event(record_id=f"r{n}", occurred_at=time) for n, time in enumerate(times)]
    )
    spans = connection.execute("SELECT project, first_event_at, last_event_at FROM sessions")
    assert [tuple(row) for row in spans] == [(PROJECT, times[1], times[2])]


def test_copied_record_does_not_create_an_empty_session(connection: sqlite3.Connection) -> None:
    repository = EventRepository(connection)
    repository.record([make_event()])
    repository.record([make_event(session_id="resumed-copy")])
    assert connection.execute("SELECT count(*) FROM sessions").fetchone()[0] == 1


def test_paths_are_redacted_too(connection: sqlite3.Connection) -> None:
    secret = "ghp_" + "Z" * 36
    event = make_event(project=f"/work/{secret}", cwd=f"/work/{secret}", git_branch=secret)
    EventRepository(connection).record([event])
    stored = rows(connection, "cwd, git_branch") + [
        tuple(row) for row in connection.execute("SELECT project FROM sessions")
    ]
    assert secret not in str(stored)


def test_stats_count_by_source_kind_and_project(connection: sqlite3.Connection) -> None:
    EventRepository(connection).record(
        [
            make_event(),
            make_tool(HOOK, "t1", EventKind.TOOL_FAILED, session_id="s2", project="/work/other"),
        ]
    )
    stats = read_stats(connection)
    assert stats.sessions == 2
    assert stats.events == 2
    assert dict(stats.by_source) == {"transcript": 1, "hook": 1}
    assert dict(stats.by_kind) == {"user_prompt": 1, "tool_failed": 1}
    assert dict(stats.by_project) == {PROJECT: 1, "/work/other": 1}
    assert stats.size_bytes > 0
