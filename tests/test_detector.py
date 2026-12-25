import sqlite3
from pathlib import Path

import pytest

from factories import make_prompt
from rearview.backfill import discover, run_backfill
from rearview.detection import HEURISTICS, detect
from rearview.models import Source
from rearview.storage.candidates import CandidateRepository
from rearview.storage.events import EventRepository
from transcripts import REJECTED, TranscriptBuilder

LATER = "2026-12-20T00:00:00.000Z"


def correction(session_id: str = "s1") -> TranscriptBuilder:
    return (
        TranscriptBuilder(session_id)
        .prompt("add dayjs", f"{session_id}-p1")
        .calls(f"{session_id}-t1", "npm install dayjs")
        .result(
            f"{session_id}-t1",
            REJECTED,
            is_error=True,
            toolDenialKind="user-rejected",
            promptId=f"{session_id}-p1",
        )
        .prompt("[Request interrupted by user for tool use]", f"{session_id}-p1", origin=None)
        .prompt("no, use pnpm", f"{session_id}-p2")
        .says("Switched.")
    )


def load(conn: sqlite3.Connection, projects: Path, *builders: TranscriptBuilder) -> None:
    for builder in builders:
        builder.write(projects)
    run_backfill(discover(projects), EventRepository(conn), projects / "home")


def signals(conn: sqlite3.Connection) -> set[str]:
    return {row[0] for row in conn.execute("SELECT heuristic FROM candidate_signals")}


def test_one_moment_is_one_candidate_with_every_signal(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    load(connection, tmp_path, correction())
    result = detect(CandidateRepository(connection), HEURISTICS, LATER)
    assert (result.sessions, result.candidates) == (1, 1)
    assert signals(connection) == {"user_interrupt", "human_denial", "pushback"}
    [(window,)] = connection.execute("SELECT window FROM candidates").fetchall()
    assert "USER THEN\nno, use pnpm" in window


def test_detection_is_incremental(tmp_path: Path, connection: sqlite3.Connection) -> None:
    repository = CandidateRepository(connection)
    load(connection, tmp_path, correction("s1"))
    detect(repository, HEURISTICS, LATER)
    before = [tuple(row) for row in connection.execute("SELECT * FROM candidates")]
    assert detect(repository, HEURISTICS, LATER).sessions == 0
    load(connection, tmp_path, correction("s2"))
    assert detect(repository, HEURISTICS, LATER).sessions == 1
    after = [tuple(row) for row in connection.execute("SELECT * FROM candidates ORDER BY rowid")]
    assert after[:1] == before
    assert len(after) == 2


def test_new_heuristic_version_looks_again(tmp_path: Path, connection: sqlite3.Connection) -> None:
    repository = CandidateRepository(connection)
    load(connection, tmp_path, correction())
    detect(repository, HEURISTICS, LATER)
    assert detect(repository, HEURISTICS[:1], LATER).sessions == 1
    assert len(signals(connection)) == 1


def test_running_session_is_left_for_later(tmp_path: Path, connection: sqlite3.Connection) -> None:
    load(connection, tmp_path, correction())
    repository = CandidateRepository(connection)
    result = detect(repository, HEURISTICS, "2026-12-01T10:05:00.000Z")
    assert (result.sessions, result.active_sessions) == (0, 1)
    assert detect(repository, HEURISTICS, LATER).sessions == 1


def test_live_rows_wait_for_their_transcript(connection: sqlite3.Connection) -> None:
    EventRepository(connection).record([make_prompt(Source.HOOK, "h1", "p1")])
    assert detect(CandidateRepository(connection), HEURISTICS, LATER).sessions == 0


@pytest.mark.parametrize("is_ours", [True, False])
def test_our_own_calls_are_never_candidates(
    tmp_path: Path, connection: sqlite3.Connection, is_ours: bool
) -> None:
    load(connection, tmp_path, correction())
    if is_ours:
        connection.execute(
            "INSERT INTO llm_calls VALUES (1, 's1', '', 'judge', 'm', 'v', 1, 0,0,0,0,0,0, NULL)"
        )
    detect(CandidateRepository(connection), HEURISTICS, LATER)
    count = connection.execute("SELECT count(*) FROM candidates").fetchone()[0]
    assert count == (0 if is_ours else 1)
