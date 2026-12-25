import dataclasses
from pathlib import Path

import pytest

from rearview.checks import parse_check
from rearview.git_state import GitPrecision, GitState
from rearview.models import EventKind
from rearview.replay.cases import Caveat, Evidence, NoCommit, Problem, ReplayCase, assess
from rearview.replay.types import FileSource, GitSource, Level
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
    return ClusterCase(
        builder.moments[-1].record_id, "s", str(project), "Use bun", "npm", "bun", ""
    )


def replayed(
    builder: TimelineBuilder,
    repo: Path,
    *,
    git_state: GitState | None = None,
    hidden: frozenset[str] = frozenset(),
    files: dict[str, str] | None = None,
    needs_files: bool | None = None,
) -> ReplayCase:
    evidence = Evidence(
        builder.moments, git_state or state(repo), hidden, lambda: files or {}, needs_files
    )
    return assess(case_for(builder, repo), evidence, NO_NPM)


def state(repo: Path, **changes: object) -> GitState:
    head = GitState(GitPrecision.EXACT, git(repo, "rev-parse", "HEAD"), "main", dirty=False)
    return dataclasses.replace(head, **changes)  # type: ignore[arg-type]


def test_replayable_case(repo: Path) -> None:
    builder = session()
    case = replayed(builder, repo)
    assert (case.problem, case.prompt, case.precision) == (None, "add zod", "exact")
    assert case.level is Level.COMMIT
    assert isinstance(case.source, GitSource)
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
    case = replayed(builder, repo)
    assert case.problem is problem


@pytest.mark.parametrize(
    ("tool", "values", "caveat"),
    [
        ("Bash", {"command": "curl https://example.com"}, Caveat.EXTERNAL),
        ("Bash", {"command": "cd a && aws s3 ls"}, Caveat.EXTERNAL),
        ("mcp__mail__read", {"id": "1"}, Caveat.EXTERNAL),
        ("WebFetch", {"url": "x"}, Caveat.EXTERNAL),
        ("Read", {"file_path": "/home/someone/data.csv"}, Caveat.OUTSIDE),
        ("Bash", {"command": "cat ~/notes.txt"}, Caveat.OUTSIDE),
        ("Bash", {"command": "ls 2>/dev/null"}, None),
        ("Read", {"file_path": "src/a.py"}, None),
    ],
)
def test_what_a_replay_cannot_repeat_is_a_caveat(
    repo: Path, tool: str, values: dict[str, str], caveat: Caveat | None
) -> None:
    builder = TimelineBuilder().user("add zod")
    builder.tool(tool, EventKind.TOOL_SUCCEEDED, **values)
    builder.tool("Bash", command="npm i zod").answer().user("no, bun")
    case = replayed(builder, repo)
    assert case.level is Level.COMMIT
    assert case.caveats == ((caveat,) if caveat else ())


@pytest.mark.parametrize("request_text", ["x\n[truncated 90 bytes]\ny", "fix this [image]"])
def test_incomplete_request(repo: Path, request_text: str) -> None:
    builder = TimelineBuilder().user(request_text).tool("Bash", command="npm i").user("no")
    case = replayed(builder, repo)
    assert case.problem is Problem.REQUEST_CUT


def test_why_there_is_no_commit(repo: Path, tmp_path: Path) -> None:
    builder = session()
    (tmp_path / "plain").mkdir()
    (repo / "untracked").mkdir()

    def reason(folder: Path, git_state: GitState) -> str:
        case = replayed(builder, folder, git_state=git_state, files={"a.py": "x"})
        assert case.level is Level.REBUILT
        return case.caveats[0]

    assert reason(tmp_path / "gone", state(repo)) is NoCommit.FOLDER_MISSING
    assert reason(tmp_path / "plain", state(repo)) is NoCommit.NOT_A_REPOSITORY
    assert reason(repo, GitState(GitPrecision.UNKNOWN)) is NoCommit.COMMIT_UNKNOWN
    assert reason(repo, state(repo, commit="1" * 40)) is NoCommit.COMMIT_GONE
    assert reason(repo / "untracked", state(repo)) is NoCommit.NOT_TRACKED
    git(repo, "config", "remote.origin.promisor", "true")
    assert reason(repo, state(repo)) is NoCommit.PARTIAL_CLONE


@pytest.mark.parametrize(
    ("files", "needs_files", "level", "problem"),
    [
        ({"a.py": "x"}, None, Level.REBUILT, None),
        ({}, False, Level.REQUEST, None),
        ({}, True, None, Problem.NEEDS_FILES),
        ({}, None, None, Problem.UNDECIDED),
    ],
)
def test_levels_without_a_commit(
    tmp_path: Path,
    files: dict[str, str],
    needs_files: bool | None,
    level: Level | None,
    problem: Problem | None,
) -> None:
    unknown = GitState(GitPrecision.UNKNOWN)
    case = replayed(session(), tmp_path, git_state=unknown, files=files, needs_files=needs_files)
    assert (case.level, case.problem, case.rebuilt_files) == (level, problem, len(files))
    assert "only part of the project" in case.prompt
    if level:
        assert case.source == FileSource(tmp_path.name, files)


def test_correction_without_a_request(repo: Path) -> None:
    builder = TimelineBuilder().user("no, bun")
    case = replayed(builder, repo)
    assert case.problem is Problem.NO_REQUEST


def test_context_holds_only_what_came_before_and_no_hint(repo: Path) -> None:
    builder = TimelineBuilder().user("one").user("two").user("three").user("four")
    builder.user("never use npm here").tool("Edit", file_path=str(repo / "src/a.py")).answer()
    builder.user(f"look at {repo}/data").user("add zod").tool(
        "Bash", command="npm i"
    ).answer().user("no, bun")
    case = replayed(builder, repo, hidden=frozenset({"m4"}))
    assert case.prompt.endswith("add zod")
    assert "- four" in case.prompt
    assert "look at ./data" in case.prompt
    assert "src/a.py" in case.prompt
    assert not any(hint in case.prompt for hint in ("- two", "never use npm", "no, bun", str(repo)))
    assert case.caveats == (Caveat.LOST_CHANGES,)
