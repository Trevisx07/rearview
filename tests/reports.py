"""A synthetic report that shows every outcome. Also used for the screenshots."""

from collections.abc import Sequence

from rearview.grading import summarize
from rearview.report.model import CheckNumbers, Evidence, Excerpt, Methods, Report, RuleReport
from rearview.storage.replays import GradedRun


def graded(
    level: str, with_rule: int, without: int, cases: Sequence[str] = ("a", "b"), undecided: int = 0
) -> list[GradedRun]:
    """Three runs per case and arm, of which the given numbers passed."""
    runs = []
    for arm, passed in (("with", with_rule), ("without", without)):
        slots = [case for case in cases for _ in range(3)]
        for number, case in enumerate(slots):
            grade = "passed" if number < passed else "violated"
            if arm == "with" and number >= len(slots) - undecided:
                grade = "undecided"
            runs.append(GradedRun(case, arm, level, grade))
    return runs


def evidence(rule: str, project: str, levels: str, *, private: bool = False) -> list[Evidence]:
    items = []
    for number, level in enumerate(levels):
        remarks = {
            "A": [],
            "B": ["the project's files were not in git"],
            "C": ["not a git repository"],
            "-": ["needs project files, but none could be rebuilt"],
        }[level]
        excerpt = Excerpt("Add <b>dates</b> to the form.", "No, we use bun here.")
        items.append(
            Evidence(
                date=f"2026-11-{24 - number:02}",
                project=project,
                canonical_rule=rule,
                level=level.strip("-"),
                rebuilt_files=4 if level == "B" else 0,
                remarks=remarks,
                excerpt=excerpt if private else None,
            )
        )
    return items


def sample_report(*, private: bool = False) -> Report:
    def rule(number: int, text: str, levels: str, **changes: object) -> RuleReport:
        values: dict[str, object] = {
            "number": number,
            "text": text,
            "state": "tested",
            "scope": "all your projects",
            "kind": "rule",
            "corrections": len(levels),
            "note": "",
            "decision": "",
            "skipped": "",
            "check": None,
            "summary": None,
            "evidence": evidence(text, "paper-shop", levels, private=private),
        }
        return RuleReport(**{**values, **changes})  # type: ignore[arg-type]

    return Report(
        created_on="2026-12-01",
        corrections=148,
        recurring=6,
        rules=[
            rule(
                1,
                "Install packages with bun. Never use npm or yarn in this project.",
                "AAAB",
                scope="paper-shop",
                check=CheckNumbers(4, 4, 3, 212, is_used=True),
                summary=summarize(graded("A", 6, 1)),
            ),
            rule(
                2,
                "Before you say that a change is done, run the test suite and report its result.",
                "ACC",
                check=CheckNumbers(2, 3, 71, 240, is_used=False),
                summary=summarize(
                    graded("A", 3, 1, ("a",)) + graded("C", 4, 4, ("b", "c"), undecided=1)
                ),
            ),
            rule(
                3,
                "Keep commit messages to one line in the imperative.",
                "BB",
                summary=summarize(graded("B", 1, 6)),
            ),
            rule(4, "Ask before you delete a file that you did not create.", "B--"),
            rule(
                5,
                "Answer in one paragraph & skip the <summary> at the end.",
                "CC",
                state="rejected",
                skipped="rejected",
                decision="Rejected on 2026-12-01: it mixes two complaints",
                note="Mixed cluster: one of the two corrections is about tone.",
            ),
        ],
        methods=Methods("sonnet", 3, 42, 1, 0.7, 0.05),
        is_synthetic=True,
    )
