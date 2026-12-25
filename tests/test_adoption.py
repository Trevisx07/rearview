"""Accepting rules and writing them, in temporary folders only."""

import re
import sqlite3
import stat
from collections.abc import Iterator
from pathlib import Path

import pytest

from rearview import config
from rearview.adoption import FileChangedError, plan_change, set_block, write_change
from rearview.cli import main
from rearview.commands import console
from rearview.storage.connection import open_database
from rearview.storage.rules import RuleDraft, RuleRepository
from sessions import add_cluster


@pytest.fixture
def claude(tmp_path: Path) -> Path:
    (tmp_path / "claude").mkdir()
    return tmp_path / "claude"


@pytest.fixture
def database(
    tmp_path: Path, claude: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[sqlite3.Connection]:
    monkeypatch.setenv(config.HOME_ENV, str(tmp_path / "home"))
    monkeypatch.setenv(config.CLAUDE_CONFIG_ENV, str(claude))
    path = tmp_path / "home" / config.DATABASE_NAME
    (tmp_path / "project").mkdir()
    with open_database(path, config.CLI_BUSY_TIMEOUT_MS) as conn:
        rules = RuleRepository(conn)
        for text, project in (("Use bun.", None), ("Run tests.", str(tmp_path / "project"))):
            cluster = add_cluster(conn, ["npm i"] * 3)
            scope = "project" if project else "user"
            rules.add(RuleDraft(cluster, text, scope, project, "claude_md", "", "", ""), "m", "p")
        yield conn


@pytest.fixture
def answer(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the user types when asked. Empty means yes."""
    replies: list[str] = []
    monkeypatch.setattr(console, "is_interactive", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: replies.pop(0) if replies else "yes")
    return replies


def state(conn: sqlite3.Connection, rule: int) -> tuple[str, str, bool]:
    row = conn.execute(
        "SELECT state, decision_reason, decided_at FROM rules WHERE rule_id = ?", (rule,)
    ).fetchone()
    return row[0], row[1], bool(row[2])


def test_accept_prints_the_line_and_writes_no_instructions(
    database: sqlite3.Connection, tmp_path: Path, claude: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["accept", "1", "--reason", "it  works"]) == 0
    output = capsys.readouterr().out
    assert "- Use bun." in output.splitlines()
    assert str(claude / "CLAUDE.md") in output
    assert state(database, 1) == ("accepted", "it works", True)
    main(["report"])
    assert re.search(r"Accepted on [\d-]{10}: it works", capsys.readouterr().out)
    assert "- Use bun." in (tmp_path / "home" / "accepted" / "rule-1.md").read_text()
    assert list(claude.iterdir()) == []


def test_reject_after_accept(database: sqlite3.Connection, tmp_path: Path) -> None:
    main(["accept", "1"])
    assert main(["reject", "1"]) == 0
    assert state(database, 1) == ("rejected", "", True)
    assert list((tmp_path / "home" / "accepted").iterdir()) == []


@pytest.mark.usefixtures("database")
def test_unknown_rule(capsys: pytest.CaptureFixture[str]) -> None:
    for command in ("accept", "reject"):
        assert main([command, "99"]) == 1
    assert "no rule with number 99" in capsys.readouterr().err


@pytest.mark.usefixtures("answer")
def test_apply_and_unapply(
    database: sqlite3.Connection, tmp_path: Path, claude: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    del database
    mine = b"# Mine\r\n\r\nno newline at the end"
    (claude / "CLAUDE.md").write_bytes(mine)
    (claude / "CLAUDE.md").chmod(0o600)
    main(["accept", "1"])
    main(["accept", "2"])
    assert main(["apply"]) == 0
    assert "+- Use bun." in capsys.readouterr().out
    assert (claude / "CLAUDE.md").read_bytes().startswith(mine)
    assert "- Use bun." in (claude / "CLAUDE.md").read_text()
    assert stat.S_IMODE((claude / "CLAUDE.md").stat().st_mode) == 0o600
    assert "- Run tests." in (tmp_path / "project" / "CLAUDE.md").read_text()
    [backup] = (tmp_path / "home" / "backups").iterdir()
    assert backup.read_bytes() == mine

    main(["apply"])
    assert "up to date" in capsys.readouterr().out
    assert main(["unapply"]) == 0
    assert (claude / "CLAUDE.md").read_bytes() == mine
    assert not (tmp_path / "project" / "CLAUDE.md").exists()
    main(["unapply"])
    assert "No file holds" in capsys.readouterr().out


@pytest.mark.usefixtures("answer")
def test_rejected_rule_leaves_with_the_next_apply(
    database: sqlite3.Connection, claude: Path
) -> None:
    del database
    (claude / "CLAUDE.md").write_text("mine\n")
    main(["accept", "1"])
    main(["apply"])
    main(["reject", "1"])
    assert "Use bun." in (claude / "CLAUDE.md").read_text()
    main(["apply"])
    assert (claude / "CLAUDE.md").read_text() == "mine\n"


@pytest.mark.parametrize("reply", ["", "y", "no", "YES please"])
def test_only_a_full_yes_writes(
    database: sqlite3.Connection, claude: Path, answer: list[str], reply: str
) -> None:
    del database
    answer.append(reply)
    main(["accept", "1"])
    assert main(["apply"]) == 1
    assert list(claude.iterdir()) == []


def test_apply_needs_a_person(
    database: sqlite3.Connection, claude: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    del database
    main(["accept", "1"])
    assert main(["apply"]) == 1
    assert "terminal" in capsys.readouterr().err
    assert list(claude.iterdir()) == []


@pytest.mark.usefixtures("database", "answer")
def test_damaged_or_binary_files_are_left_alone(claude: Path) -> None:
    main(["accept", "1"])
    for content in (b"<!-- rearview:begin -->\nx", b"\xff\xfe\x00"):
        (claude / "CLAUDE.md").write_bytes(content)
        assert main(["apply"]) == 1
        assert (claude / "CLAUDE.md").read_bytes() == content


def test_file_that_changed_after_the_preview(tmp_path: Path) -> None:
    path = tmp_path / "CLAUDE.md"
    path.write_text("a")
    change = plan_change(path, lambda text: set_block(text, ["r"]))
    path.write_text("b")
    with pytest.raises(FileChangedError):
        write_change(change, tmp_path / "backups")
    assert path.read_text() == "b"


def test_link_stays_a_link(tmp_path: Path) -> None:
    (tmp_path / "real.md").write_text("a")
    (tmp_path / "CLAUDE.md").symlink_to("real.md")
    change = plan_change(tmp_path / "CLAUDE.md", lambda text: set_block(text, ["r"]))
    write_change(change, tmp_path / "backups")
    assert (tmp_path / "CLAUDE.md").is_symlink()
    assert "- r" in (tmp_path / "real.md").read_text()


def test_flag_adds_a_note(database: sqlite3.Connection, capsys: pytest.CaptureFixture[str]) -> None:
    del database
    assert main(["flag", "1", "Mixed cluster: two complaints."]) == 0
    main(["rules"])
    assert "Mixed cluster: two complaints." in capsys.readouterr().out
    main(["flag", "1", ""])
    main(["rules"])
    assert "Mixed cluster" not in capsys.readouterr().out
