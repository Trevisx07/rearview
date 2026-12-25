from datetime import UTC, datetime
from pathlib import Path

import pytest

from rearview import theme
from rearview.cli import main
from rearview.clock import parse_since
from rearview.config import CLAUDE_CONFIG_ENV, DATABASE_NAME, ERROR_LOG_NAME, HOME_ENV
from rearview.doctor import Tools, run_checks
from transcripts import PROJECT, TranscriptBuilder

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    claude_dir = tmp_path / "claude"
    TranscriptBuilder().prompt("use pnpm").calls("t1").result("t1").write(claude_dir / "projects")
    monkeypatch.setenv(HOME_ENV, str(tmp_path / "home"))
    monkeypatch.setenv(CLAUDE_CONFIG_ENV, str(claude_dir))
    return tmp_path / "home"


def test_init_backfill_status(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["init"]) == 0
    assert (home / DATABASE_NAME).exists()
    assert main(["backfill"]) == 0
    assert "2 new" in capsys.readouterr().out
    assert main(["status"]) == 0
    output = capsys.readouterr().out
    for expected in ("transcript", "user_prompt", "tool_succeeded", PROJECT, "KB"):
        assert expected in output


def test_dry_run_writes_nothing(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["backfill", "--dry-run"]) == 0
    assert "2 events" in capsys.readouterr().out
    assert not home.exists()


def test_backfill_project_filter(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["backfill", "--project", "/work/other", "--dry-run"]) == 0
    assert "No transcripts found" in capsys.readouterr().out
    assert not home.exists()


@pytest.mark.usefixtures("home")
def test_status_before_init_says_what_to_run(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["status"]) == 1
    assert "init" in capsys.readouterr().err


@pytest.mark.usefixtures("home")
def test_invalid_since_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stop:
        main(["backfill", "--since", "last week"])
    assert stop.value.code == 2
    assert "2026-12-01 or 7d" in capsys.readouterr().err


def test_since_accepts_days_and_dates() -> None:
    assert parse_since("7d", NOW) == "2026-12-03T12:00:00.000Z"
    local_midnight = datetime(2026, 12, 1).astimezone().astimezone(UTC)
    assert parse_since("2026-12-01", NOW).startswith(local_midnight.strftime("%Y-%m-%dT%H:%M"))


def tools(**versions: str | None) -> Tools:
    found: dict[str, str | None] = {
        "claude": "2.1.358 (Claude Code)",
        "uv": "uv 0.10.3",
        "git": "git version 2.34.1",
    }
    found.update(versions)
    return Tools(version_of=lambda name: found[name])


def failing(home: Path, tools: Tools) -> dict[str, str]:
    env = {HOME_ENV: str(home), CLAUDE_CONFIG_ENV: str(home.parent / "claude")}
    return {check.name: check.fix for check in run_checks(env, tools) if check.fix}


def test_doctor_passes_on_a_healthy_setup(home: Path) -> None:
    main(["init"])
    assert failing(home, tools()) == {}


def test_doctor_does_not_create_anything(home: Path) -> None:
    assert "init" in failing(home, tools())["database"]
    assert not home.exists()


def test_doctor_explains_missing_and_old_tools(home: Path) -> None:
    main(["init"])
    problems = failing(home, tools(uv=None, claude="2.1.300 (Claude Code)"))
    assert set(problems) == {"uv", "claude"}
    assert "2.1.335" in problems["claude"]


def test_doctor_reports_capture_failures(home: Path) -> None:
    main(["init"])
    (home / ERROR_LOG_NAME).write_text("2026-12-01T10:00:00.000Z OperationalError events.py:9\n")
    assert ERROR_LOG_NAME in failing(home, tools())["capture"]


def test_palette_is_defined_once() -> None:
    source = Path(theme.__file__).parent
    tokens = [theme.CHARCOAL, theme.AMBER, theme.GREEN, theme.RED, theme.GREY]
    assert tokens == ["#1E1E1E", "#E8A33D", "#6BBF8A", "#D9544D", "#9AA0A6"]
    for path in source.rglob("*.py"):
        if path.name != "theme.py":
            assert not any(token in path.read_text(encoding="utf-8") for token in tokens)


def test_colour_is_off_unless_asked_for() -> None:
    assert theme.paint("rule", theme.AMBER, enabled=False) == "rule"
    assert theme.paint("rule", theme.AMBER, enabled=True) == "\x1b[38;2;232;163;61mrule\x1b[0m"
