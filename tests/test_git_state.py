import json
import sqlite3
import sys
import time
from io import BytesIO
from pathlib import Path

import pytest

from factories import make_event
from rearview import git_state
from rearview.backfill import discover, infer_commits, run_backfill
from rearview.capture import run
from rearview.config import CLI_BUSY_TIMEOUT_MS, DATABASE_NAME, HOME_ENV
from rearview.git_state import GitPrecision, GitState, read_git_state
from rearview.storage.connection import open_database
from rearview.storage.events import EventRepository
from rearview.storage.git_snapshots import GitSnapshotRepository
from repos import git, make_repo
from transcripts import TranscriptBuilder

DAY_1, DAY_2, DAY_3 = (f"2026-12-0{day}T00:00:00Z" for day in (1, 2, 3))


def snapshots(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
    query = "SELECT commit_sha, branch, dirty, precision FROM git_snapshots ORDER BY observed_at"
    return [tuple(row) for row in conn.execute(query)]


def test_reads_commit_branch_and_dirty_flag(tmp_path: Path) -> None:
    [commit] = make_repo(tmp_path, DAY_1)
    assert read_git_state(tmp_path, 5) == GitState(GitPrecision.EXACT, commit, "main", False)
    (tmp_path / "file.txt").write_text("edited")
    assert read_git_state(tmp_path, 5) == GitState(GitPrecision.EXACT, commit, "main", True)


def test_detached_head_has_no_branch(tmp_path: Path) -> None:
    [commit] = make_repo(tmp_path, DAY_1)
    git(tmp_path, "checkout", "-q", "--detach")
    assert read_git_state(tmp_path, 5) == GitState(GitPrecision.EXACT, commit, None, False)


def test_folder_outside_a_repository_has_no_state(tmp_path: Path) -> None:
    assert read_git_state(tmp_path, 5) is None


def test_slow_git_is_cut_off_and_unknown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make_repo(tmp_path, DAY_1)
    slow = (sys.executable, "-c", "import time; time.sleep(5)")
    monkeypatch.setattr(git_state, "_STATUS", slow)
    started = time.perf_counter()
    assert read_git_state(tmp_path, 0.1) == GitState(GitPrecision.UNKNOWN)
    assert time.perf_counter() - started < 2


@pytest.mark.parametrize(
    ("event", "count"), [("SessionStart", 1), ("UserPromptSubmit", 1), ("Stop", 0)]
)
def test_hook_records_state_at_start_and_at_each_prompt(
    tmp_path: Path, event: str, count: int
) -> None:
    [commit] = make_repo(tmp_path / "repo", DAY_1)
    payload = {
        "session_id": "s1",
        "prompt_id": "p1",
        "cwd": str(tmp_path / "repo"),
        "hook_event_name": event,
        "prompt": "go",
    }
    run(BytesIO(json.dumps(payload).encode()), {HOME_ENV: str(tmp_path / "home")})
    with open_database(tmp_path / "home" / DATABASE_NAME, CLI_BUSY_TIMEOUT_MS) as conn:
        assert snapshots(conn) == [(commit, "main", 0, "exact")] * count


def backfill_prompt(conn: sqlite3.Connection, tmp_path: Path, project: Path, **fields: str) -> None:
    builder = TranscriptBuilder(cwd=str(project)).prompt(
        "go", timestamp="2026-12-02T12:00:00.000Z", **fields
    )
    builder.write(tmp_path / "projects")
    run_backfill(discover(tmp_path / "projects"), EventRepository(conn), tmp_path / "home")


def test_backfill_infers_the_commit_from_branch_and_time(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    commits = make_repo(tmp_path / "repo", DAY_1, DAY_2, DAY_3)
    backfill_prompt(connection, tmp_path, tmp_path / "repo")
    repository = GitSnapshotRepository(connection)
    assert infer_commits(repository) == 1
    assert snapshots(connection) == [(commits[1], "main", None, "inferred")]
    assert infer_commits(repository) == 0


@pytest.mark.parametrize("branch", ["deleted-branch", "HEAD", "--all"])
def test_commit_that_cannot_be_inferred_is_unknown(
    tmp_path: Path, connection: sqlite3.Connection, branch: str
) -> None:
    make_repo(tmp_path / "repo", DAY_1)
    backfill_prompt(connection, tmp_path, tmp_path / "repo", gitBranch=branch)
    infer_commits(GitSnapshotRepository(connection))
    assert snapshots(connection) == [(None, branch, None, "unknown")]


def test_exact_state_is_never_shadowed_by_a_guess(
    tmp_path: Path, connection: sqlite3.Connection
) -> None:
    make_repo(tmp_path / "repo", DAY_1)
    EventRepository(connection).record([make_event(session_id="s1", record_id="other")])
    repository = GitSnapshotRepository(connection)
    exact = GitState(GitPrecision.EXACT, "abc", "main", True)
    repository.record("s1", "2026-12-02T12:00:00.090Z", exact)
    connection.execute("DELETE FROM events")
    backfill_prompt(connection, tmp_path, tmp_path / "repo")
    assert infer_commits(repository) == 0
    assert snapshots(connection) == [("abc", "main", 1, "exact")]
