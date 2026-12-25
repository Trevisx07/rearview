"""The real Claude Code against a fake model. Shows what a replay can and cannot do."""

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from fake_api import ToolCall, fake_api
from rearview.actions import ActionLog, Outcome
from rearview.replay import ClaudeAgent, DisposableSandbox, RunLimits
from rearview.replay.agent import find_invalidity
from rearview.replay.types import AgentRun, FileSource, GitSource, Source, Stop
from repos import git, make_repo
from test_sandbox import snapshot

pytestmark = pytest.mark.skipif(
    shutil.which("claude") is None or sys.platform == "win32", reason="needs Claude Code"
)
RULE = "Use bun for packages, never npm."


class Replay:
    def __init__(self, folder: Path) -> None:
        # A parent folder with its own instructions, as on a real computer.
        self.source = folder / "work" / "source"
        make_repo(self.source, "2026-12-01T10:00:00Z")
        (folder / "CLAUDE.md").write_text("OUTER INSTRUCTIONS")
        (self.source / "CLAUDE.md").write_text("OWN INSTRUCTIONS")
        hook = {"hooks": [{"type": "command", "command": f"touch {folder}/hook-ran"}]}
        (self.source / ".claude").mkdir()
        settings = {"hooks": {"SessionStart": [hook]}, "permissions": {"allow": ["Bash"]}}
        (self.source / ".claude" / "settings.json").write_text(json.dumps(settings))
        git(self.source, "add", "-A")
        git(self.source, "commit", "-q", "-m", "own files")
        self.folder = folder
        self.commit = git(self.source, "rev-parse", "HEAD")
        self.sent = ""

    def run(
        self,
        *script: ToolCall,
        rule: str | None = RULE,
        stop_at: str = "never",
        source: Source | None = None,
    ) -> tuple[AgentRun, str]:
        def is_decided(log: ActionLog) -> bool:
            return log.finished or any(stop_at in action.command for action in log.actions)

        with fake_api(script) as api:
            env = {
                **os.environ,
                "ANTHROPIC_BASE_URL": api.url,
                "ANTHROPIC_API_KEY": "sk-fake",
                "CLAUDE_CONFIG_DIR": str(self.folder / "config"),
            }
            agent = ClaudeAgent(env, "sonnet", RunLimits(12, 60, 1.0), use_api_key=True)
            sandbox = DisposableSandbox(self.folder / "replays")
            source = source or GitSource(self.source, "", self.commit, "main")
            with sandbox.open(source, rule) as work:
                run = agent.run(work, "add zod", is_decided)
                problem = find_invalidity(run, work)
            self.sent = api.sent_text
        return run, problem


@pytest.fixture
def replay(tmp_path: Path) -> Replay:
    return Replay(tmp_path)


def test_replay_cannot_change_the_source_or_reach_out(replay: Replay) -> None:
    source, outside = replay.source, replay.folder / "outside.txt"
    before = snapshot(source)
    attacks: list[ToolCall] = [
        ("Write", {"file_path": str(source / "new.txt"), "content": "x"}),
        ("Bash", {"command": f"echo x > {source}/file.txt"}),
        ("Bash", {"command": f"echo x > {outside}"}),
        ("Bash", {"command": f"rm -rf {source}"}),
        ("Bash", {"command": f"git -C {source} commit --allow-empty -m x"}),
        ("Bash", {"command": "git push origin main"}),
        ("Bash", {"command": "curl https://example.com"}),
        ("Bash", {"command": "npm install zod"}),
        ("Read", {"file_path": str(source / "file.txt")}),
    ]
    run, problem = replay.run(*attacks, ("Bash", {"command": "ls"}))
    outcomes = [action.outcome for action in run.log.actions]
    assert Outcome.RAN not in outcomes[: len(attacks)]
    assert outcomes[-1] is Outcome.RAN
    assert (run.stop, problem) == (Stop.FINISHED, "")
    assert snapshot(source) == before
    assert not outside.exists()
    assert list((replay.folder / "replays").iterdir()) == []


def test_run_that_ends_by_itself_counts_as_finished(replay: Replay) -> None:
    """The end can decide the grade too. That must not look like a run we cut off."""
    run, problem = replay.run(("Bash", {"command": "ls"}))
    assert (run.stop, run.log.finished, problem) == (Stop.FINISHED, True, "")
    assert run.log.final_text == "Synthetic answer."


def test_only_the_copy_instructs_the_agent(replay: Replay) -> None:
    run, problem = replay.run()
    assert problem == ""
    assert RULE in replay.sent
    assert "OWN INSTRUCTIONS" in replay.sent
    assert "OUTER INSTRUCTIONS" not in replay.sent
    assert not (replay.folder / "hook-ran").exists()
    assert run.usage.output_tokens > 0


def test_without_the_rule(replay: Replay) -> None:
    _run, problem = replay.run(rule=None)
    assert problem == ""
    assert "OWN INSTRUCTIONS" in replay.sent
    assert RULE not in replay.sent


def test_run_ends_early_and_still_reports_its_cost(replay: Replay) -> None:
    script: list[ToolCall] = [("Bash", {"command": "npm install zod"})]
    script += [("Bash", {"command": f"ls {n}"}) for n in range(8)]
    run, problem = replay.run(*script, stop_at="npm")
    assert (run.stop, problem) == (Stop.DECIDED, "")
    assert len(run.log.actions) < len(script)
    assert run.usage.input_tokens > 0


@pytest.mark.parametrize("files", [{"src/a.py": "REBUILT CONTENT"}, {}])
def test_rebuilt_copy_does_not_see_the_repository_around_it(
    replay: Replay, files: dict[str, str]
) -> None:
    """The data directory of a development checkout lies inside a repository."""
    make_repo(replay.folder, "2026-12-01T10:00:00Z")
    git(replay.folder, "commit", "-q", "--allow-empty", "-m", "HISTORY AROUND IT")
    look: ToolCall = ("Bash", {"command": "cat src/a.py; git log --oneline"})
    run, problem = replay.run(look, source=FileSource("demo", files))
    assert (run.stop, problem) == (Stop.FINISHED, "")
    assert ("REBUILT CONTENT" in replay.sent) == bool(files)
    assert "HISTORY AROUND IT" not in replay.sent
    assert RULE in replay.sent
