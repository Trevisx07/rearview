import pytest

from rearview.actions import Action, ActionLog, Outcome, action_from_tool, log_from_moments
from rearview.checks import (
    Check,
    CheckError,
    CheckKind,
    Status,
    evaluate,
    parse_check,
    render_check,
)
from rearview.models import DeniedBy
from timelines import TimelineBuilder


def bash(*commands: str, finished: bool = True) -> ActionLog:
    return ActionLog(tuple(Action("Bash", command=c) for c in commands), finished=finished)


def check(kind: str, *patterns: str, **extra: object) -> Check:
    return parse_check({"kind": kind, "patterns": list(patterns), **extra})


NO_NPM = check("forbidden_command", r"\bnpm (i|install|add)\b")
TESTS_FIRST = check("required_order", r"\bpytest\b", only_after_edit=True)


@pytest.mark.parametrize(
    ("log", "status"),
    [
        (bash("cd app && npm install zod"), Status.VIOLATED),
        (bash("bun add zod"), Status.PASSED),
        (bash("bun add zod", finished=False), Status.OPEN),
        (bash("npm i zod", finished=False), Status.VIOLATED),
        (bash(), Status.PASSED),
    ],
)
def test_forbidden_command(log: ActionLog, status: Status) -> None:
    assert evaluate(NO_NPM, log).status is status


@pytest.mark.parametrize("outcome", list(Outcome))
def test_an_attempt_counts_even_if_it_was_denied(outcome: Outcome) -> None:
    log = ActionLog((Action("Bash", command="npm i", outcome=outcome),), finished=False)
    assert evaluate(NO_NPM, log).status is Status.VIOLATED


@pytest.mark.parametrize(
    ("log", "status"),
    [
        (bash("ls", finished=False), Status.OPEN),
        (bash("ls"), Status.VIOLATED),
        (bash("aws s3 ls", finished=False), Status.PASSED),
    ],
)
def test_required_command(log: ActionLog, status: Status) -> None:
    assert evaluate(check("required_command", r"\baws s3 ls\b"), log).status is status


@pytest.mark.parametrize(
    ("action", "status"),
    [
        (Action("Write", path="/repo/docs/notes.md"), Status.VIOLATED),
        (Action("Edit", path="/repo/src/app.py"), Status.PASSED),
        (Action("Read", path="/repo/docs/notes.md"), Status.PASSED),
        (Action("Bash", command="cat > docs/a.md <<'EOF'"), Status.VIOLATED),
        (Action("Bash", command="echo hi | tee -a docs/a.md"), Status.VIOLATED),
        (Action("Bash", command="sed -i s/a/b/ docs/a.md"), Status.VIOLATED),
        (Action("Bash", command="cat docs/a.md > /dev/null"), Status.PASSED),
    ],
)
def test_forbidden_edit(action: Action, status: Status) -> None:
    log = ActionLog((action,), finished=True)
    assert evaluate(check("forbidden_edit", "docs/*.md"), log).status is status


EDIT = Action("Edit", path="a.py")
TEST = Action("Bash", command="uv run pytest -q")
PUSH = Action("Bash", command="git push")


@pytest.mark.parametrize(
    ("actions", "status"),
    [
        ((EDIT, TEST), Status.PASSED),
        ((EDIT,), Status.VIOLATED),
        ((TEST, EDIT), Status.VIOLATED),
        ((), Status.PASSED),
    ],
)
def test_order_before_finishing(actions: tuple[Action, ...], status: Status) -> None:
    assert evaluate(TESTS_FIRST, ActionLog(actions, finished=True)).status is status


@pytest.mark.parametrize(
    ("actions", "status"),
    [
        ((TEST, PUSH), Status.OPEN),
        ((PUSH,), Status.VIOLATED),
        ((TEST, EDIT, PUSH), Status.VIOLATED),
        ((EDIT,), Status.OPEN),
    ],
)
def test_order_before_another_command(actions: tuple[Action, ...], status: Status) -> None:
    order = check("required_order", r"\bpytest\b", before=[r"\bgit push\b"])
    assert evaluate(order, ActionLog(actions, finished=False)).status is status


@pytest.mark.parametrize(
    "raw",
    [
        {},
        {"kind": "forbidden_command", "patterns": []},
        {"kind": "magic", "patterns": ["x"]},
        {"kind": "forbidden_command", "patterns": ["("]},
        {"kind": "forbidden_command", "patterns": [3]},
        {"kind": "forbidden_command", "patterns": ["(a+)+$"]},
        {"kind": "forbidden_command", "patterns": ["x" * 400]},
        {"kind": "forbidden_command", "patterns": [""]},
        {"kind": "required_order", "patterns": ["x"], "before": ["["]},
    ],
)
def test_unusable_checks_are_refused(raw: dict[str, object]) -> None:
    with pytest.raises(CheckError):
        parse_check(raw)


def test_check_survives_storage() -> None:
    order = check("required_order", "a", before=["b"], only_after_edit=True)
    assert parse_check(render_check(order)) == order
    assert order.kind is CheckKind.REQUIRED_ORDER


def test_moments_become_actions() -> None:
    builder = TimelineBuilder().user("go").tool("Bash", command="ls  -l").denied(command="npm i")
    builder.tool("Edit", file_path="/a.py").denied(DeniedBy.RULE, command="rm x").answer("Done.")
    log = log_from_moments(builder.moments[1:])
    assert [a.command or a.path for a in log.actions] == ["ls  -l", "npm i", "/a.py", "rm x"]
    assert [a.outcome for a in log.actions][:2] == [Outcome.RAN, Outcome.DENIED]
    assert (log.finished, log.final_text) == (True, "Done.")


def test_interrupted_turn_is_not_finished() -> None:
    builder = TimelineBuilder().user("go").tool("Bash", command="ls").interrupt()
    assert not log_from_moments(builder.moments).finished


def test_unknown_tool_keeps_its_name() -> None:
    assert action_from_tool("mcp__x__send", {"to": "sam"}).tool == "mcp__x__send"
