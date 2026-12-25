import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from rearview.actions import Action, ActionLog
from rearview.checks import parse_check
from rearview.grading import Outcome, grade_runs, summarize
from rearview.grading.judge import render_runs
from rearview.jsontypes import JsonObject, JsonValue
from rearview.llm import ErrorKind, LlmError, LlmRequest, RateLimitedError, Usage
from rearview.replay.cases import PROMPT_VERSION, ReplayCase
from rearview.replay.experiment import Experiment, plan
from rearview.replay.types import AgentRun, Arm, GitSource, Level, Source, Stop, Workspace
from rearview.storage.llm_calls import LlmCallRepository, internal_session_ids
from rearview.storage.replays import GradedRun, ReplayRepository, StoredCase, UngradedRun
from rearview.storage.rules import CheckAttempt, Rule, RuleDraft, RuleRepository
from sessions import add_cluster

NPM: JsonObject = {"kind": "forbidden_command", "patterns": ["npm"]}
CASES = [
    ReplayCase(name, "add zod", Level.REBUILT, GitSource(Path("/r"), "", "c", "main"))
    for name in "ab"
]


class FakeSandbox:
    def __init__(self) -> None:
        self.rules: list[str | None] = []

    @contextmanager
    def open(self, _source: Source, rule: str | None) -> Iterator[Workspace]:
        self.rules.append(rule)
        root = Path("/copy")
        yield Workspace(root, root, root / "log", root / "CLAUDE.md" if rule else None)


class FakeAgent:
    """Uses npm unless it was given the rule. Each entry of errors spoils one run."""

    def __init__(self, *errors: LlmError | None, loads_rule: bool = True) -> None:
        self.errors = list(errors)
        self.loads_rule = loads_rule
        self.count = 0
        self.decided: list[bool] = []

    def run(
        self, workspace: Workspace, _prompt: str, is_decided: Callable[[ActionLog], bool]
    ) -> AgentRun:
        self.count += 1
        error = self.errors.pop(0) if self.errors else None
        command = "bun add zod" if workspace.rule_file else "npm i zod"
        log = ActionLog((Action("Bash", command=command),), finished=True, final_text="Done.")
        self.decided.append(is_decided(log))
        loaded = (workspace.rule_file,) if workspace.rule_file and self.loads_rule else ()
        return AgentRun(
            f"run-{self.count}",
            "big",
            Usage(10, 0, 0, 5, 0.1),
            9,
            log,
            Stop.FINISHED,
            loaded,
            error,
        )


class Setup:
    def __init__(self, conn: sqlite3.Connection, spec: JsonObject | None = NPM) -> None:
        self.conn = conn
        self.store = ReplayRepository(conn, "sonnet", PROMPT_VERSION)
        self.check = parse_check(spec) if spec else None
        cluster = add_cluster(conn, ["npm i"] * 3)
        draft = RuleDraft(cluster, "Use bun.", "user", None, "claude_md", "", "", "")
        rules = RuleRepository(conn)
        rule_id = rules.add(draft, "m", "p")
        rules.save_checks(rule_id, [CheckAttempt(spec)] if spec else [], "v")
        self.rule: Rule = rules.rules()[0]
        self.store.save_cases(
            self.rule.rule_id,
            [
                StoredCase(
                    case.candidate_id, "/r", "", "c", "main", "exact", "add zod", "", "B", 1, []
                )
                for case in CASES
            ],
        )

    def run(self, agent: FakeAgent, runs: int = 3) -> list[str]:
        experiment = Experiment(self.store, LlmCallRepository(self.conn), FakeSandbox(), agent, 1)
        trials = plan(1, CASES, runs, self.store)
        return [problem for _trial, problem in experiment.run(1, "Use bun.", self.check, trials)]


@pytest.fixture
def setup(connection: sqlite3.Connection) -> Setup:
    return Setup(connection)


def test_arms_alternate_and_are_balanced(setup: Setup) -> None:
    trials = plan(1, CASES, 3, setup.store)
    arms = [trial.arm for trial in trials]
    assert arms.count(Arm.WITH) == arms.count(Arm.WITHOUT) == 6
    assert arms[:4] == [Arm.WITHOUT, Arm.WITH, Arm.WITH, Arm.WITHOUT]


def test_from_runs_to_outcome(setup: Setup) -> None:
    agent = FakeAgent()
    assert setup.run(agent) == [""] * 12
    assert True in agent.decided
    grade_runs(setup.rule, setup.store, NoModel(), "m")
    summary = summarize(setup.store.graded_runs(1))
    assert summary.outcome is Outcome.IMPROVED
    assert (summary.with_rule.passed, summary.with_rule.runs) == (6, 6)
    assert (summary.without.passed, summary.without.runs) == (0, 6)
    assert [(level.level, level.cases) for level in summary.levels] == [("B", 2)]


def test_finished_runs_are_not_repeated(setup: Setup) -> None:
    setup.run(FakeAgent(), runs=1)
    assert len(plan(1, CASES, 1, setup.store)) == 0
    assert len(plan(1, CASES, 3, setup.store)) == 8


def test_every_run_is_logged_and_never_seen_as_history(setup: Setup) -> None:
    setup.run(FakeAgent(), runs=1)
    assert {f"run-{n}" for n in range(1, 5)} <= internal_session_ids(setup.conn)
    usage = setup.store.usage()
    assert (usage.runs, usage.tokens_per_run, usage.output_tokens_per_run) == (4, 15, 5)


def test_run_without_the_rule_loaded_is_invalid_and_repeated(setup: Setup) -> None:
    problems = setup.run(FakeAgent(loads_rule=False), runs=1)
    assert sorted(problems) == ["", "", "the rule was not loaded", "the rule was not loaded"]
    assert {trial.arm for trial in plan(1, CASES, 1, setup.store)} == {Arm.WITH}


def test_passing_failure_spoils_only_its_own_run(setup: Setup) -> None:
    problems = setup.run(FakeAgent(LlmError(ErrorKind.TRANSIENT, "odd")), runs=1)
    assert problems == ["transient: odd", "", "", ""]


def test_usage_limit_stops_the_rest_and_keeps_what_is_done(setup: Setup) -> None:
    agent = FakeAgent(None, RateLimitedError())
    with pytest.raises(RateLimitedError):
        setup.run(agent)
    assert agent.count == 2
    assert setup.store.valid_runs(1).total() >= 1


class NoModel:
    def complete(self, _request: LlmRequest) -> JsonObject:
        raise AssertionError("no model call expected")


class Grader:
    """Finds a violation wherever npm was used."""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def complete(self, request: LlmRequest) -> JsonObject:
        self.prompts.append(request.prompt)
        grades: list[JsonValue] = [
            {"run": n, "evidence": "x", "grade": "violated" if "npm" in part else "passed"}
            for n, part in enumerate(request.prompt.split("RUN ")[1:], start=1)
        ]
        return {"runs": [*grades, {"run": 99, "evidence": "", "grade": "passed"}]}


def test_model_grades_once_and_does_not_learn_the_arm(connection: sqlite3.Connection) -> None:
    setup, grader = Setup(connection, spec=None), Grader()
    setup.run(FakeAgent())
    for _ in range(2):
        grade_runs(setup.rule, setup.store, grader, "m")
    assert len(grader.prompts) == 2
    assert not any("with" in prompt.lower() for prompt in grader.prompts)
    assert summarize(setup.store.graded_runs(1)).outcome is Outcome.IMPROVED


def test_run_cut_off_without_a_violation_is_undecided(setup: Setup) -> None:
    setup.run(FakeAgent(), runs=1)
    setup.conn.execute("UPDATE replay_runs SET stop = 'limit'")
    grade_runs(setup.rule, setup.store, NoModel(), "m")
    summary = summarize(setup.store.graded_runs(1))
    assert summary.undecided == 2
    assert summary.outcome is Outcome.NOT_ENOUGH_CASES


def test_levels_are_counted_apart() -> None:
    runs = [
        GradedRun(case, arm, level, "passed" if arm == "with" else "violated")
        for case, level in (("a", "A"), ("b", "C"))
        for arm in ("with", "without") * 3
    ]
    summary = summarize(runs)
    assert summary.outcome is Outcome.IMPROVED
    assert [(item.level, item.with_rule.runs) for item in summary.levels] == [("A", 3), ("C", 3)]


def test_grader_sees_what_was_written() -> None:
    action = Action("Write", path="a.py", content="x" * 5_000)
    text = render_runs("r", [UngradedRun("s", "do it", ActionLog((action,) * 9, finished=True))])
    assert "WROTE:" in text
    assert "(cut)" in text
    assert text.count("x") < 10_000


def test_no_runs() -> None:
    assert summarize([]).outcome is Outcome.NOT_ENOUGH_CASES
