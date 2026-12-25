"""propose, replay and rules from the command line, with a scripted writer and agent."""

import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from rearview import config
from rearview.actions import Action, ActionLog
from rearview.cli import main
from rearview.commands import models, replaying
from rearview.git_state import GitPrecision, GitState
from rearview.jsontypes import JsonValue
from rearview.llm import CallOutcome, LlmRequest, Usage
from rearview.replay.types import AgentRun, Stop, Workspace
from rearview.storage.connection import open_database
from rearview.storage.git_snapshots import GitSnapshotRepository
from repos import make_repo
from sessions import add_cluster


class ScriptedWriter:
    def send(self, request: LlmRequest) -> CallOutcome:
        if request.purpose == "file-needs":
            cases: list[JsonValue] = [
                {"case": n, "reason": "x", "needs_files": n > 1} for n in (1, 2, 3)
            ]
            return CallOutcome("needs", request.model, Usage(), 1, output={"cases": cases})
        rule: dict[str, JsonValue] = {
            "cluster": 1,
            "rule": "Use bun, never npm.",
            "kind": "claude_md",
            "procedure": "",
            "present_line": "",
            "check_kind": "forbidden_command",
            "patterns": ["npm"],
            "before": [],
            "only_after_edit": False,
        }
        return CallOutcome("writer", request.model, Usage(), 1, output={"rules": [rule]})


class ScriptedAgent:
    runs = 0

    def run(
        self, workspace: Workspace, _prompt: str, is_decided: Callable[[ActionLog], bool]
    ) -> AgentRun:
        ScriptedAgent.runs += 1
        command = "bun add x" if workspace.rule_file else "npm i x"
        log = ActionLog((Action("Bash", command=command),), finished=True)
        is_decided(log)
        loaded = (workspace.rule_file,) if workspace.rule_file else ()
        name = f"run-{ScriptedAgent.runs}"
        return AgentRun(name, "big", Usage(), 1, log, Stop.FINISHED, loaded)


@pytest.fixture
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[sqlite3.Connection]:
    monkeypatch.setenv(config.HOME_ENV, str(tmp_path / "home"))
    monkeypatch.setenv(config.CLAUDE_CONFIG_ENV, str(tmp_path / "claude"))
    monkeypatch.setattr(models, "ClaudeCli", lambda *_args, **_options: ScriptedWriter())
    monkeypatch.setattr(replaying, "ClaudeAgent", lambda *_args, **_options: ScriptedAgent())
    ScriptedAgent.runs = 0
    path = tmp_path / "home" / config.DATABASE_NAME
    with open_database(path, config.CLI_BUSY_TIMEOUT_MS) as conn:
        yield conn


def add_history(conn: sqlite3.Connection, repo: Path) -> None:
    [commit] = make_repo(repo, "2026-12-01T09:00:00Z")
    add_cluster(conn, ["npm i a"] * 3, [str(repo)] * 3)
    state = GitState(GitPrecision.EXACT, commit, "main", dirty=False)
    for row in conn.execute("SELECT session_id FROM sessions").fetchall():
        GitSnapshotRepository(conn).record(row[0], "2026-12-01T10:03:00.000Z", state)


def test_from_cluster_to_outcome(
    database: sqlite3.Connection, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add_history(database, tmp_path / "repo")
    assert main(["propose"]) == 0
    assert main(["rules"]) == 0
    assert "caught 3 of 3 past mistakes" in capsys.readouterr().out

    assert main(["replay", "--dry-run"]) == 0
    assert "18 agent runs" in capsys.readouterr().out
    assert ScriptedAgent.runs == 0
    assert main(["rules"]) == 0
    assert "not replayed yet" in capsys.readouterr().out

    assert main(["replay", "--cases", "2"]) == 0
    output = capsys.readouterr().out
    assert "improved: 6 of 6 passed with the rule, 0 of 6 without, at level A" in output
    assert ScriptedAgent.runs == 12
    assert main(["replay", "--cases", "2"]) == 0
    assert ScriptedAgent.runs == 12
    assert main(["rules"]) == 0
    assert "tested, line for CLAUDE.md" in capsys.readouterr().out
    assert main(["status"]) == 0
    assert "1 rule tested in 12 runs" in capsys.readouterr().out


def test_too_few_cases_run_nothing(
    database: sqlite3.Connection, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add_cluster(database, ["npm i a"] * 3, [str(tmp_path)] * 3)
    main(["propose"])
    assert main(["replay", "--dry-run"]) == 0
    assert "3 a model has not yet decided" in capsys.readouterr().out
    assert main(["replay"]) == 0
    output = capsys.readouterr().out
    assert "2 needs project files" in output
    assert "1 at level C, the request alone" in output
    assert "not enough replayable cases" in output
    assert ScriptedAgent.runs == 0


def test_run_limit_is_checked_before_anything_starts(
    database: sqlite3.Connection, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add_history(database, tmp_path / "repo")
    (tmp_path / "home" / config.SETTINGS_NAME).write_text("max_replays_per_run = 10\n")
    main(["propose"])
    assert main(["replay"]) == 1
    assert "The limit is 10" in capsys.readouterr().err
    assert ScriptedAgent.runs == 0


@pytest.mark.usefixtures("database")
def test_no_rules_yet(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["rules"]) == 0
    assert "propose" in capsys.readouterr().out
    assert main(["replay"]) == 1
