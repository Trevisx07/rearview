import json
import sqlite3
from pathlib import Path

import pytest

from rearview.actions import Action, ActionLog
from rearview.checks import parse_check
from rearview.jsontypes import JsonObject, JsonValue
from rearview.llm import LlmRequest
from rearview.proposals import Gate, InstructionFile, Proposer, read_instructions
from rearview.proposals.validation import find_memorised_names, try_check
from rearview.storage.moments import session_moments
from rearview.storage.rules import RuleRepository
from sessions import add_cluster

GATE = Gate(min_caught=0.6, max_false_flags=0.05)
NPM: JsonObject = {"kind": "forbidden_command", "patterns": [r"\bnpm (i|install)\b"]}


def answer(cluster: int, **changes: JsonValue) -> dict[str, JsonValue]:
    return {
        "cluster": cluster,
        "rule": "Use bun for packages, never npm.",
        "kind": "claude_md",
        "procedure": "",
        "present_line": "",
        "check_kind": "forbidden_command",
        "patterns": [r"\bnpm (i|install)\b"],
        "before": [],
        "only_after_edit": False,
        **changes,
    }


class Writer:
    """Plays one prepared answer per call."""

    def __init__(self, *answers: list[JsonValue]) -> None:
        self.answers = list(answers)
        self.prompts: list[str] = []

    def complete(self, request: LlmRequest) -> JsonObject:
        self.prompts.append(request.prompt)
        return {"rules": self.answers.pop(0)}


def run(
    conn: sqlite3.Connection,
    writer: Writer,
    files: list[InstructionFile] | None = None,
    gate: Gate = GATE,
) -> RuleRepository:
    repository = RuleRepository(conn)
    Proposer(
        repository,
        lambda session: session_moments(conn, session),
        lambda _project: files or [],
        writer,
        model="m",
        gate=gate,
    ).run(3)
    return repository


def test_rule_with_a_proven_check(connection: sqlite3.Connection) -> None:
    cluster = add_cluster(connection, ["npm i a", "npm install b", "npm i c"])
    [rule] = run(connection, Writer([answer(cluster)])).rules()
    assert (rule.grading, rule.state, rule.scope) == ("code", "proposed", "project")
    assert rule.check is not None
    [attempt] = RuleRepository(connection).attempts(rule.rule_id)
    assert (attempt.flagged_cases, attempt.cases, attempt.flagged_others) == (3, 3, 0)


def test_rule_across_projects_is_for_the_user(connection: sqlite3.Connection) -> None:
    cluster = add_cluster(
        connection, ["npm i a", "npm i b", "npm i c"], projects=["/a", "/b", "/b"]
    )
    [rule] = run(connection, Writer([answer(cluster)])).rules()
    assert (rule.scope, rule.project) == ("user", None)


def test_failed_check_is_written_again_once(connection: sqlite3.Connection) -> None:
    cluster = add_cluster(connection, ["npm i a", "npm i b", "npm i c"])
    writer = Writer([answer(cluster, patterns=["yarn"])], [answer(cluster, rule="ignored")])
    [rule] = run(connection, writer).rules()
    assert "flags only 0 of the 3" in writer.prompts[1]
    assert (rule.grading, rule.text) == ("code", "Use bun for packages, never npm.")


@pytest.mark.parametrize("second", [{"patterns": ["("]}, {"check_kind": "none"}, {"cluster": 99}])
def test_second_failure_falls_back_to_the_judge(
    connection: sqlite3.Connection, second: dict[str, JsonValue]
) -> None:
    cluster = add_cluster(connection, ["npm i a", "npm i b", "npm i c"])
    writer = Writer([answer(cluster, patterns=["yarn"])], [{**answer(cluster), **second}])
    [rule] = run(connection, writer).rules()
    assert (rule.grading, rule.check) == ("judge", None)
    assert len(writer.prompts) == 2


def test_existing_rules_are_not_written_again(connection: sqlite3.Connection) -> None:
    cluster = add_cluster(connection, ["npm i a", "npm i b", "npm i c"])
    run(connection, Writer([answer(cluster)]))
    assert len(run(connection, Writer()).rules()) == 1


def test_stricter_gate_renews_the_check_and_keeps_the_rule(connection: sqlite3.Connection) -> None:
    cluster = add_cluster(connection, ["npm i a", "npm i b", "yarn add c"])
    [before] = run(connection, Writer([answer(cluster)])).rules()
    stricter = Gate(min_caught=0.9, max_false_flags=0.05)
    writer = Writer([answer(cluster, rule="changed", patterns=["npm", "yarn"])])
    [after] = run(connection, writer, gate=stricter).rules()
    assert "RULE TO KEEP: Use bun" in writer.prompts[0]
    assert "yarn add c" in writer.prompts[0]
    assert (after.rule_id, after.text, after.grading) == (before.rule_id, before.text, "code")
    assert after.check != before.check
    run(connection, Writer(), gate=stricter)


def test_check_that_still_passes_is_kept_without_a_call(connection: sqlite3.Connection) -> None:
    cluster = add_cluster(connection, ["npm i a", "npm i b", "npm i c"])
    [before] = run(connection, Writer([answer(cluster)])).rules()
    [after] = run(connection, Writer(), gate=Gate(1.0, 0.0)).rules()
    assert after.check == before.check


def test_old_check_is_out_of_use_once_it_fails(connection: sqlite3.Connection) -> None:
    cluster = add_cluster(connection, ["npm i a", "npm i b", "yarn add c"])
    run(connection, Writer([answer(cluster)]))
    writer = Writer([answer(cluster)], [answer(cluster)])
    [rule] = run(connection, writer, gate=Gate(1.0, 0.0)).rules()
    assert (rule.grading, rule.check) == ("judge", None)


def test_rule_with_a_decision_is_left_alone(connection: sqlite3.Connection) -> None:
    cluster = add_cluster(connection, ["npm i a", "npm i b", "npm i c"])
    run(connection, Writer([answer(cluster)]))
    connection.execute("UPDATE rules SET state = 'accepted'")
    run(connection, Writer(), gate=Gate(1.0, 0.0))


@pytest.mark.parametrize(
    ("pattern", "names"),
    [
        (r"\bpython3?\s+[\w./-]*main\.py\s", ["main.py"]),
        (r"\.py\b.*--(?:images|all)\b", ["--images"]),
        (r"\bcd\s+shop-front\b", ["shop-front"]),
        (r"\bpython3?\s+[\w./-]+\.py\b", []),
        (r"\bnpm\s+install\b.*--save-dev", []),
        (r"\bcat\s+package\.json", []),
    ],
)
def test_names_from_one_project_are_found(pattern: str, names: list[str]) -> None:
    check = parse_check({"kind": "forbidden_command", "patterns": [pattern]})
    seen = logs("python main.py --images x")
    assert find_memorised_names(check, seen, ["/home/sam/shop-front"]) == names


def test_present_line_must_really_be_in_the_file(connection: sqlite3.Connection) -> None:
    first = add_cluster(connection, ["npm i a", "npm i b", "npm i c"])
    second = add_cluster(connection, ["npm i d", "npm i e", "npm i f"])
    files = [InstructionFile("/work/CLAUDE.md", "# Rules\n- Use  bun, not npm\n")]
    writer = Writer(
        [answer(first, present_line="- Use bun, not npm"), answer(second, present_line="invented")]
    )
    rules = run(connection, writer, files).rules()
    assert [rule.present_in for rule in rules] == ["/work/CLAUDE.md", ""]


def test_small_clusters_get_no_rule(connection: sqlite3.Connection) -> None:
    add_cluster(connection, ["npm i a", "npm i b"])
    writer = Writer()
    assert run(connection, writer).rules() == []
    assert writer.prompts == []


def logs(*commands: str) -> list[ActionLog]:
    return [ActionLog((Action("Bash", command=c),), finished=True) for c in commands]


@pytest.mark.parametrize(
    ("mistakes", "others", "problem"),
    [
        (("npm i", "npm i", "ls"), ("ls", "ls"), ""),
        (("npm i", "ls", "ls"), ("ls",), "flags only 1 of the 3"),
        (("npm i", "npm i", "ls", "ls"), ("ls",), "flags only 2 of the 4"),
        (("npm i", "npm i"), ("npm i", *("ls",) * 9), "also flags 1 of 10"),
        (("npm i", "npm i"), ("npm i", *("ls",) * 19), ""),
    ],
)
def test_check_must_catch_the_mistake_and_little_else(
    mistakes: tuple[str, ...], others: tuple[str, ...], problem: str
) -> None:
    attempt = try_check(NPM, logs(*mistakes), logs(*others), [], GATE).attempt
    assert problem in attempt.problem
    assert bool(attempt.problem) == bool(problem)


def test_instructions_come_from_the_project_its_parents_and_the_user(tmp_path: Path) -> None:
    project = tmp_path / "work" / "demo"
    (project / ".claude").mkdir(parents=True)
    (tmp_path / "work" / "AGENTS.md").write_text("parent")
    (project / ".claude" / "CLAUDE.md").write_text("own, password is hunter")
    (tmp_path / "user").mkdir()
    (tmp_path / "user" / "CLAUDE.md").write_text("mine")
    files = read_instructions(str(project), tmp_path / "user")
    assert [file.text for file in files][1:] == ["parent", "mine"]
    assert "hunter" not in files[0].text


def test_prompt_holds_the_actions_and_no_window(connection: sqlite3.Connection) -> None:
    cluster = add_cluster(connection, ["npm i a", "npm i b", "npm i c"])
    writer = Writer([answer(cluster)])
    run(connection, writer)
    assert "Bash: npm i a" in writer.prompts[0]
    assert "REQUEST" not in writer.prompts[0]
    assert json.dumps(writer.prompts[0]).isascii()
