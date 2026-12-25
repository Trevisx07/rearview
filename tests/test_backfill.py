import os
import sqlite3
from pathlib import Path
from typing import Any

from rearview.backfill import DryRunSink, discover, run_backfill
from rearview.capture.normalize import event_from_hook
from rearview.storage.events import EventRepository, WriteResult
from transcripts import PROJECT, TranscriptBuilder

SINCE = "2026-12-01T10:00:02.000Z"


def session(session_id: str = "s1") -> TranscriptBuilder:
    return (
        TranscriptBuilder(session_id)
        .prompt("run the tests")
        .calls(f"{session_id}-t1")
        .result(f"{session_id}-t1")
        .says("Done.")
    )


def snapshot(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
    events = conn.execute("SELECT * FROM events ORDER BY id")
    sessions = conn.execute("SELECT * FROM sessions ORDER BY 1")
    return [tuple(row) for row in [*events, *sessions]]


def test_discovery_finds_sessions_and_subagents(tmp_path: Path) -> None:
    main = session().write(tmp_path)
    nested = tmp_path / "-work-demo" / "s1" / "subagents" / "agent-a1.jsonl"
    nested.parent.mkdir(parents=True)
    nested.write_text("")
    (tmp_path / "-work-demo" / "notes.txt").write_text("")
    assert [found.path for found in discover(tmp_path)] == [main, nested]
    assert {found.project for found in discover(tmp_path)} == {PROJECT, "-work-demo"}


def test_discovery_filters_by_project(tmp_path: Path) -> None:
    wanted = session("s1").write(tmp_path)
    session("s2").write(tmp_path, "-work-other")
    assert [found.path for found in discover(tmp_path, project=PROJECT)] == [wanted]


def test_discovery_skips_files_untouched_since(tmp_path: Path) -> None:
    old = session("s1").write(tmp_path)
    os.utime(old, (0, 0))
    recent = session("s2").write(tmp_path)
    assert [found.path for found in discover(tmp_path, since=SINCE)] == [recent]


def test_project_is_the_folder_the_session_started_in(tmp_path: Path) -> None:
    builder = TranscriptBuilder(cwd="/work/demo/src").prompt("a").prompt("b", cwd=PROJECT)
    builder.write(tmp_path)
    [found] = discover(tmp_path)
    assert found.project == PROJECT


def test_missing_projects_folder_means_nothing_to_do(tmp_path: Path) -> None:
    assert list(discover(tmp_path / "absent")) == []


def test_backfill_twice_changes_nothing(tmp_path: Path, connection: sqlite3.Connection) -> None:
    session("s1").write(tmp_path)
    session("s2").write(tmp_path)
    repository = EventRepository(connection)
    first = run_backfill(discover(tmp_path), repository, tmp_path / "home")
    before = snapshot(connection)
    second = run_backfill(discover(tmp_path), repository, tmp_path / "home")
    assert first.written == WriteResult(added=6)
    assert second.written == WriteResult(known=6)
    assert snapshot(connection) == before


def test_live_session_backfilled_later_has_no_duplicates(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    repository = EventRepository(connection)
    common = {"session_id": "s1", "prompt_id": "p1", "cwd": PROJECT}
    call = {"tool_name": "Bash", "tool_input": {"command": "npm test"}}
    payloads: list[dict[str, Any]] = [
        {"hook_event_name": "SessionStart", "source": "startup"},
        {"hook_event_name": "UserPromptSubmit", "prompt": "run the tests"},
        {"hook_event_name": "PermissionRequest", **call},
        {"hook_event_name": "PostToolUse", **call, "tool_use_id": "s1-t1", "tool_response": {}},
        {"hook_event_name": "Stop", "last_assistant_message": "Done."},
    ]
    for payload in payloads:
        event = event_from_hook({**common, **payload}, PROJECT, "2026-12-01T10:00:00.000Z")
        assert event is not None
        repository.record([event])
    session("s1").write(tmp_path)

    report = run_backfill(discover(tmp_path), repository, tmp_path / "home")

    assert report.written == WriteResult(added=3, replaced=3)
    kinds = [row[0] for row in connection.execute("SELECT kind FROM moments ORDER BY kind")]
    assert kinds == ["session_started", "tool_succeeded", "turn_ended", "user_prompt"]


def test_message_typed_while_claude_works_is_stored_once(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    """Hooks report such a message under the prompt id of the turn already running."""
    repository = EventRepository(connection)
    attachment = {
        "type": "queued_command",
        "commandMode": "prompt",
        "origin": {"kind": "human"},
        "prompt": "stop, use pnpm",
        "source_uuid": "q1",
    }
    live = [
        event_from_hook(
            {
                "session_id": "s1",
                "prompt_id": "p1",
                "hook_event_name": "UserPromptSubmit",
                "prompt": prompt,
            },
            PROJECT,
            f"2026-12-01T10:00:0{second}.050Z",
        )
        for second, prompt in enumerate(["go", "stop, use pnpm"])
    ]
    builder = TranscriptBuilder().prompt("go").add("attachment", attachment=attachment)
    builder.write(tmp_path)
    repository.record([event for event in live if event])
    run_backfill(discover(tmp_path), repository, tmp_path / "home")
    repository.record([event for event in live if event])
    texts = [row[0] for row in connection.execute("SELECT payload ->> 'text' FROM moments")]
    assert texts == ["go", "stop, use pnpm"]


def test_sessions_started_by_us_are_skipped_wherever_they_ran(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    session("ours").write(tmp_path)
    session("theirs").write(tmp_path)
    report = run_backfill(
        discover(tmp_path),
        EventRepository(connection),
        tmp_path / "home",
        internal_sessions=frozenset({"ours"}),
    )
    assert (report.internal, report.files) == (1, 1)


def test_events_before_since_are_left_out(tmp_path: Path, connection: sqlite3.Connection) -> None:
    session().write(tmp_path)
    repository = EventRepository(connection)
    report = run_backfill(discover(tmp_path), repository, tmp_path / "home", since=SINCE)
    assert report.written.added == 2


def test_own_sessions_are_not_imported(tmp_path: Path, connection: sqlite3.Connection) -> None:
    home = tmp_path / "home"
    TranscriptBuilder(cwd=str(home / "replay" / "run-1")).prompt("judge this").write(tmp_path)
    report = run_backfill(discover(tmp_path), EventRepository(connection), home)
    assert (report.internal, report.written.added) == (1, 0)


def test_unreadable_file_does_not_stop_the_run(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    session("s1").write(tmp_path)
    session("s2").write(tmp_path)
    found = list(discover(tmp_path))
    found[0].path.unlink()
    report = run_backfill(found, EventRepository(connection), tmp_path / "home")
    assert (report.files, report.failed_files, report.written.added) == (1, 1, 3)


def test_dry_run_counts_each_record_once(tmp_path: Path) -> None:
    session("s1").write(tmp_path)
    session("s1").write(tmp_path, "-work-copy")
    report = run_backfill(discover(tmp_path), DryRunSink(), tmp_path / "home")
    assert report.written == WriteResult(added=3, known=3)
