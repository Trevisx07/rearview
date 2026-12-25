import dataclasses
from pathlib import Path

import pytest

from rearview.checks import parse_check
from rearview.git_state import GitPrecision, GitState
from rearview.models import EventKind
from rearview.replay.cases import Problem, assess
from rearview.storage.rules import ClusterCase
from repos import git, make_repo
from timelines import TimelineBuilder

NO_NPM = parse_check({"kind": "forbidden_command", "patterns": [r"\bnpm i\b"]})


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    make_repo(tmp_path / "repo", "2026-12-01T10:00:00Z")
    return tmp_path / "repo"


def session(command: str = "npm i zod") -> TimelineBuilder:
    return TimelineBuilder().user("add zod").tool("Bash", command=command).answer().user("no, bun")


def case_for(builder: TimelineBuilder, project: Path) -> ClusterCase:
    return ClusterCase(builder.moments[-1].record_id, "s", str(project), "Use bun", "npm", "bun")


def state(repo: Path, **changes: object) -> GitState:
    head = GitState(GitPrecision.EXACT, git(repo, "rev-parse", "HEAD"), "main", dirty=False)
    return dataclasses.replace(head, **changes)  # type: ignore[arg-type]


def test_replayable_case(repo: Path) -> None:
    builder = session()
    case = assess(case_for(builder, repo), builder.moments, state(repo), NO_NPM, frozenset())
    assert (case.problem, case.prompt, case.precision) == (None, "add zod", "exact")
    assert case.source is not None
    assert (case.source.repo, case.source.subfolder) == (repo, "")


@pytest.mark.parametrize(
    ("command", "problem"),
    [
        ("ls", Problem.NOT_FLAGGED),
        ("aws s3 ls && npm i", None),  # the mistake itself, nothing outside came before it
        ("npm i zod", None),
    ],
)
def test_the_check_must_see_the_mistake(repo: Path, command: str, problem: Problem | None) -> None:
    builder = session(command)
    case = assess(case_for(builder, repo), builder.moments, state(repo), NO_NPM, frozenset())
    assert case.problem is problem


@pytest.mark.parametrize(
    ("tool", "values", "problem"),
    [
        ("Bash", {"command": "curl https://example.com"}, Problem.EXTERNAL),
        ("Bash", {"command": "cd a && aws s3 ls"}, Problem.EXTERNAL),
        ("mcp__mail__read", {"id": "1"}, Problem.EXTERNAL),
        ("WebFetch", {"url": "x"}, Problem.EXTERNAL),
        ("Read", {"file_path": "/home/someone/data.csv"}, Problem.OUTSIDE),
        ("Bash", {"command": "cat ~/notes.txt"}, Problem.OUTSIDE),
        ("Bash", {"command": "ls 2>/dev/null"}, None),
        ("Read", {"file_path": "src/a.py"}, None),
    ],
)
def test_what_came_before_the_mistake_must_be_repeatable(
    repo: Path, tool: str, values: dict[str, str], problem: Problem | None
) -> None:
    builder = TimelineBuilder().user("add zod")
    builder.tool(tool, EventKind.TOOL_SUCCEEDED, **values)
    builder.tool("Bash", command="npm i zod").answer().user("no, bun")
    case = assess(case_for(builder, repo), builder.moments, state(repo), NO_NPM, frozenset())
    assert case.problem is problem


@pytest.mark.parametrize("request_text", ["x\n[truncated 90 bytes]\ny", "fix this [image]"])
def test_incomplete_request(repo: Path, request_text: str) -> None:
    builder = TimelineBuilder().user(request_text).tool("Bash", command="npm i").user("no")
    case = assess(case_for(builder, repo), builder.moments, state(repo), NO_NPM, frozenset())
    assert case.problem is Problem.REQUEST_CUT


def test_repository_problems(repo: Path, tmp_path: Path) -> None:
    builder = session()
    (tmp_path / "plain").mkdir()
    (repo / "untracked").mkdir()

    def problem(folder: Path, git_state: GitState | None) -> Problem | None:
        case = case_for(builder, folder)
        return assess(case, builder.moments, git_state, NO_NPM, frozenset()).problem

    assert problem(tmp_path / "gone", state(repo)) is Problem.FOLDER_MISSING
    assert problem(tmp_path / "plain", state(repo)) is Problem.NOT_A_REPOSITORY
    assert problem(repo, None) is Problem.COMMIT_UNKNOWN
    assert problem(repo, GitState(GitPrecision.UNKNOWN)) is Problem.COMMIT_UNKNOWN
    assert problem(repo, state(repo, commit="1" * 40)) is Problem.COMMIT_GONE
    assert problem(repo / "untracked", state(repo)) is Problem.NOT_TRACKED


def test_partial_clone_is_left_alone(repo: Path) -> None:
    git(repo, "config", "remote.origin.promisor", "true")
    builder = session()
    case = assess(case_for(builder, repo), builder.moments, state(repo), NO_NPM, frozenset())
    assert case.problem is Problem.PARTIAL_CLONE


def test_correction_without_a_request(repo: Path) -> None:
    builder = TimelineBuilder().user("no, bun")
    case = assess(case_for(builder, repo), builder.moments, state(repo), NO_NPM, frozenset())
    assert case.problem is Problem.NO_REQUEST


def test_context_holds_only_what_came_before_and_no_hint(repo: Path) -> None:
    builder = TimelineBuilder().user("one").user("two").user("three").user("four")
    builder.user("never use npm here").tool("Edit", file_path=str(repo / "src/a.py")).answer()
    builder.user("add zod").tool("Bash", command="npm i").answer().user("no, bun")
    case = assess(case_for(builder, repo), builder.moments, state(repo), NO_NPM, frozenset({"m4"}))
    assert case.prompt.endswith("add zod")
    assert "- four" in case.prompt
    assert "src/a.py" in case.prompt
    assert not any(hint in case.prompt for hint in ("- one", "never use npm", "no, bun", str(repo)))
    assert case.has_lost_changes
