"""The demo with scripted models: it runs every stage and never touches the user's data."""

import json
import re
import sqlite3
import uuid
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import ClassVar

import numpy as np
import pytest

from rearview import clustering, config
from rearview.actions import Action, ActionLog
from rearview.cli import main
from rearview.commands import models, replaying
from rearview.jsontypes import JsonObject, JsonValue
from rearview.llm import CallOutcome, LlmRequest, Usage
from rearview.replay.types import AgentRun, Stop, Workspace
from transcripts import TranscriptBuilder

TESTS, CATALOG = "Run the tests with shoptest, never pytest", "List changes in pending.md"
PRIVATE = "PRIVATE INSTRUCTIONS"
EXAMPLE = Path(__file__).parents[1] / "plugin" / "examples" / "paper-shop"


class ScriptedModel:
    """Answers judge and propose from the words in the prompt."""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def send(self, request: LlmRequest) -> CallOutcome:
        self.prompts.append(request.prompt)
        output = self._judge(request) if request.purpose == "judge" else self._propose(request)
        name = f"call-{len(self.prompts)}"
        return CallOutcome(name, request.model, Usage(), 1, output=output)

    def _judge(self, request: LlmRequest) -> JsonObject:
        verdicts: list[JsonValue] = []
        for number, case in enumerate(re.split(r"<case\b", request.prompt)[1:], start=1):
            rule = TESTS if "shoptest" in case else CATALOG if "pending.md" in case else ""
            verdict: JsonObject = {
                "case": number,
                "is_correction": bool(rule),
                "confidence": 0.9,
                "category": "tooling",
                "what_agent_did": "x",
                "what_user_wanted": "y",
                "generalizable": bool(rule),
                "canonical_rule": rule,
            }
            verdicts.append(verdict)
        return {"verdicts": verdicts}

    def _propose(self, request: LlmRequest) -> JsonObject:
        rules: list[JsonValue] = []
        for number, text in enumerate(re.split(r"(?m)^CLUSTER \d+", request.prompt)[1:], start=1):
            is_tests = TESTS in text
            rule: JsonObject = {
                "cluster": number,
                "rule": TESTS if is_tests else CATALOG,
                "kind": "claude_md",
                "procedure": "",
                "present_line": "",
                "check_kind": "forbidden_command" if is_tests else "forbidden_edit",
                "patterns": [r"\bpytest\b" if is_tests else "catalog/*"],
                "before": [],
                "only_after_edit": False,
            }
            rules.append(rule)
        return {"rules": rules}


class ScriptedAgent:
    """Makes both mistakes unless the copy holds a rule."""

    runs: ClassVar[list[str]] = []

    def run(
        self, workspace: Workspace, _prompt: str, is_decided: Callable[[ActionLog], bool]
    ) -> AgentRun:
        # Two replays run at once, so a shared counter could hand out the same name twice.
        name = str(uuid.uuid4())
        self.runs.append(name)
        assert (workspace.root / "catalog" / "prices.json").exists()
        actions = (
            (Action("Bash", command="shoptest"),)
            if workspace.rule_file
            else (
                Action("Bash", command="pytest -q"),
                Action("Edit", path="catalog/prices.json"),
            )
        )
        log = ActionLog(actions, finished=True)
        is_decided(log)
        loaded = (workspace.rule_file,) if workspace.rule_file else ()
        return AgentRun(name, "big", Usage(), 1, log, Stop.FINISHED, loaded)


class TwoTopics:
    model = "fake"
    dimension = 2

    def embed(self, texts: Sequence[str]) -> clustering.Matrix:
        rows = [[1, 0] if "shoptest" in text else [0, 1] for text in texts]
        return np.array(rows, dtype=np.float32)


@pytest.fixture
def model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[ScriptedModel]:
    scripted = ScriptedModel()
    claude = tmp_path / "claude"
    TranscriptBuilder().prompt(PRIVATE).write(claude / "projects")
    (claude / "CLAUDE.md").write_text(PRIVATE)
    monkeypatch.setenv(config.HOME_ENV, str(tmp_path / "home"))
    monkeypatch.setenv(config.CLAUDE_CONFIG_ENV, str(claude))
    monkeypatch.setattr(models, "ClaudeCli", lambda *_args, **_options: scripted)
    monkeypatch.setattr(replaying, "ClaudeAgent", lambda *_args, **_options: ScriptedAgent())
    monkeypatch.setattr(clustering, "FastEmbedEmbedder", lambda _folder: TwoTopics())
    ScriptedAgent.runs.clear()
    yield scripted


def test_demo_runs_every_stage(
    model: ScriptedModel, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["demo"]) == 0
    output = capsys.readouterr().out
    assert output.count("improved: 4 of 4 passed with the rule, 0 of 4 without, at level A") == 2
    assert "Synthetic demo data." in output
    assert "Synthetic demo data." in (tmp_path / "home/demo/data/report.html").read_text()
    calls = len(model.prompts)

    assert main(["demo"]) == 0
    assert len(model.prompts) == calls
    assert len(ScriptedAgent.runs) == 16


def test_demo_and_history_never_meet(model: ScriptedModel, tmp_path: Path) -> None:
    home = tmp_path / "home"
    main(["init"])
    main(["backfill"])
    before = events(home)
    main(["demo"])
    assert events(home) == before == {"s1"}
    assert len(events(home / "demo" / "data")) == 10
    assert "s1" not in events(home / "demo" / "data")
    assert not any(PRIVATE in prompt for prompt in model.prompts)
    main(["backfill"])
    assert events(home) == before


def events(home: Path) -> set[str]:
    with sqlite3.connect(home / config.DATABASE_NAME) as conn:
        return {row[0] for row in conn.execute("SELECT session_id FROM sessions")}


def test_dry_run_calls_no_model(
    model: ScriptedModel, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["demo", "--dry-run"]) == 0
    assert "9 candidates to judge" in capsys.readouterr().out
    assert model.prompts == []
    assert not (tmp_path / "home" / config.DATABASE_NAME).exists()


@pytest.mark.usefixtures("model")
def test_stats_keep_demo_and_history_apart(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["stats"]) == 1
    assert "rearview init" in capsys.readouterr().err
    main(["init"])
    assert main(["demo"]) == 0
    capsys.readouterr()
    assert main(["stats", "--markdown"]) == 0
    real, demo = capsys.readouterr().out.split("### Synthetic demo", 1)
    assert "No labels yet." in real
    assert "No replays yet." in real
    assert "shoptest" not in real
    assert f". {TESTS} | A, 2 cases | 4 of 4 | 0 of 4 | Improved |" in demo
    assert "| 16 |" in demo
    assert main(["stats"]) == 0
    assert "|" not in capsys.readouterr().out


def test_example_names_no_real_place() -> None:
    for path in sorted((EXAMPLE / "sessions").glob("*.jsonl")):
        for line in path.read_text().splitlines():
            record = json.loads(line)
            assert record["cwd"] == "{{PROJECT}}"
            assert record["version"] == "synthetic"


def test_nothing_in_the_project_hints_at_the_conventions() -> None:
    text = "".join(p.read_text() for p in sorted((EXAMPLE / "project").rglob("*.*")) if p.is_file())
    assert not re.search(r"shoptest|pytest|pending|price sheet|do not edit|generated", text, re.I)
