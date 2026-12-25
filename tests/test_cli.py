import os
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from rearview import clustering, theme
from rearview.cli import main
from rearview.clock import parse_since
from rearview.commands import models
from rearview.config import CLAUDE_CONFIG_ENV, DATABASE_NAME, ERROR_LOG_NAME, HOME_ENV
from rearview.doctor import Tools, run_checks
from rearview.jsontypes import JsonValue
from rearview.llm import CallOutcome, LlmRequest, Usage
from repos import make_repo
from transcripts import PROJECT, TranscriptBuilder

PLUGIN_DIR = Path(__file__).parents[1] / "plugin"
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
    project = home.parent / "project"
    if not project.exists():
        make_repo(project, "2026-12-01T10:00:00Z")
    return {check.name: check.fix for check in run_checks(env, tools, project) if check.fix}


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


class ScriptedJudge:
    """Replaces the claude process. It confirms every case with the same rule."""

    def __init__(self) -> None:
        self.calls = 0

    def send(self, request: LlmRequest) -> CallOutcome:
        self.calls += 1
        verdict: dict[str, JsonValue] = {
            "is_correction": True,
            "confidence": 0.9,
            "category": "tooling",
            "what_agent_did": "used npm",
            "what_user_wanted": "pnpm",
            "generalizable": True,
            "canonical_rule": "Use pnpm, not npm",
        }
        cases: list[JsonValue] = [
            {"case": number, **verdict} for number in range(1, request.items + 1)
        ]
        usage = Usage(input_tokens=100, output_tokens=10, cost_usd=0.01)
        return CallOutcome(f"judge-{self.calls}", "m", usage, 5, output={"verdicts": cases})


@pytest.fixture
def corrected(home: Path, monkeypatch: pytest.MonkeyPatch) -> ScriptedJudge:
    """A database with three finished sessions, each holding one correction."""
    for number in range(3):
        session = TranscriptBuilder(f"c{number}").prompt("add dayjs", f"c{number}-p1")
        session.calls(f"c{number}-t").result(f"c{number}-t", promptId=f"c{number}-p1").says("Done")
        session.prompt(f"no, use pnpm {number}", f"c{number}-p2").says("Switched")
        session.write(home.parent / "claude" / "projects")
    scripted = ScriptedJudge()
    monkeypatch.setattr(models, "ClaudeCli", lambda *_args, **_options: scripted)
    assert main(["init"]) == main(["backfill"]) == main(["detect"]) == 0
    return scripted


def test_detect_prints_counts_per_heuristic(
    corrected: ScriptedJudge, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["detect"]) == 0
    output = capsys.readouterr().out
    assert "Searched 0 " in output
    assert "3  pushback" in output
    assert corrected.calls == 0


def test_judge_dry_run_makes_no_calls(
    corrected: ScriptedJudge, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["judge", "--dry-run", "--limit", "2"]) == 0
    output = capsys.readouterr().out
    assert "2 candidates" in output
    assert "1 call" in output
    assert corrected.calls == 0


def test_judge_label_eval(
    corrected: ScriptedJudge, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert main(["judge"]) == 0
    assert corrected.calls == 1
    assert "110 tokens" in capsys.readouterr().out
    replies = iter(["y", "y", "n"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(replies))
    assert main(["label"]) == 0
    assert "use pnpm" in capsys.readouterr().out
    assert main(["eval", "judge"]) == 0
    output = capsys.readouterr().out
    assert "0.67" in output
    assert "2 of 3" in output
    assert "pushback" in output


def test_cluster_and_list(
    corrected: ScriptedJudge, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    del corrected
    main(["judge"])
    monkeypatch.setattr(clustering, "FastEmbedEmbedder", lambda _folder: SameEverywhere())
    assert main(["cluster"]) == 0
    assert "1 cluster" in capsys.readouterr().out
    assert main(["cluster", "--sweep"]) == 0
    assert "0.65" in capsys.readouterr().out
    assert main(["clusters"]) == 0
    output = capsys.readouterr().out
    assert "Use pnpm, not npm" in output
    assert "3 corrections" in output
    assert main(["status"]) == 0
    stages = capsys.readouterr().out
    for line in ("3 candidates", "3 judged", "3 corrections", "1 cluster", "1 model call"):
        assert line in stages


class SameEverywhere:
    model = "fake"
    dimension = 2

    def embed(self, texts: list[str]) -> clustering.Matrix:
        return np.array([[1, 0]] * len(texts), dtype=np.float32)


@pytest.mark.usefixtures("home")
@pytest.mark.parametrize("command", [["label"], ["eval", "judge"], ["clusters"]])
def test_later_stages_say_what_is_missing(
    command: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    main(["init"])
    assert main(command) == 1
    assert "Run " in capsys.readouterr().err


def test_cluster_without_the_extra_says_how_to_install_it(
    home: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    del home
    main(["init"])
    monkeypatch.setitem(sys.modules, "rearview.clustering", None)
    assert main(["cluster"]) == 1
    assert "cluster extra" in capsys.readouterr().err


def test_everyday_commands_do_not_load_the_clustering_libraries() -> None:
    probe = "import sys, rearview.cli; print({'numpy', 'sklearn', 'fastembed'} & set(sys.modules))"
    result = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "set()"


def test_doctor_warns_when_a_project_cannot_replay_exactly(home: Path, tmp_path: Path) -> None:
    def advice(project: Path) -> str:
        env = {HOME_ENV: str(home), CLAUDE_CONFIG_ENV: str(tmp_path)}
        [check] = [c for c in run_checks(env, tools(), project) if c.name == "replay"]
        return f"{check.detail} {check.fix}"

    (tmp_path / "plain").mkdir()
    make_repo(tmp_path / "repo", "2026-12-01T10:00:00Z")
    (tmp_path / "repo" / "project").mkdir()
    (tmp_path / "repo" / "project" / "a.py").write_text("x")
    assert "not in git" in advice(tmp_path / "plain")
    assert "untracked inside the repository" in advice(tmp_path / "repo" / "project")
    assert "at level A" in advice(tmp_path / "repo")
    assert "git init" not in advice(tmp_path / "repo")


def test_report_skill_runs_without_a_usable_python3(tmp_path: Path) -> None:
    """The python3 of a system can be older than the plugin needs, so the skill goes through uv."""
    plugin, data, project = (tmp_path / name for name in ("plugin", "data", "project"))
    shutil.copytree(
        PLUGIN_DIR / "src", plugin / "src", ignore=shutil.ignore_patterns("__pycache__")
    )
    shutil.copytree(PLUGIN_DIR / "scripts", plugin / "scripts")
    broken = tmp_path / "bin"
    broken.mkdir()
    for name in ("python", "python3"):
        (broken / name).write_text("#!/bin/sh\necho too old >&2\nexit 1\n")
        (broken / name).chmod(0o755)
    # The project the user is in must not decide which Python runs.
    project.mkdir()
    (project / "pyproject.toml").write_text(
        '[project]\nname = "x"\nversion = "1"\nrequires-python = ">=3.99"\n'
    )
    env = {name: value for name, value in os.environ.items() if name != HOME_ENV}
    env |= {
        "PATH": f"{broken}{os.pathsep}{env['PATH']}",
        "CLAUDE_PLUGIN_ROOT": str(plugin),
        "CLAUDE_PLUGIN_DATA": str(data),
        CLAUDE_CONFIG_ENV: str(tmp_path / "claude"),
    }

    def launch(command: str) -> str:
        done = subprocess.run(
            command, shell=True, cwd=project, capture_output=True, text=True, env=env, check=False
        )
        return done.stdout + done.stderr

    skill = (PLUGIN_DIR / "skills" / "report" / "SKILL.md").read_text()
    commands = re.findall(r"^\d\. `(.+)`$", skill, re.MULTILINE)
    assert commands == re.findall(r"^  - Bash\((.+)\)$", skill, re.MULTILINE)
    status, report, page = commands
    assert "rearview init" in launch(status)
    launch(status.removesuffix("status") + "init")
    assert (data / "rearview.db").exists()
    assert "rearview propose" in launch(report)
    assert "report.html" in launch(page)
