"""Grades finished runs, by code where a check exists, and sums up each rule."""

from collections.abc import Sequence
from dataclasses import dataclass

from rearview.checks import Status, evaluate, parse_check
from rearview.grading.judge import PROMPT_VERSION, judge_runs
from rearview.grading.outcome import ArmCount, Outcome, decide
from rearview.llm import Completer
from rearview.payload import build_payload
from rearview.storage.replays import Grade, GradedRun, ReplayRepository
from rearview.storage.rules import Rule

_GRADES = {
    Status.PASSED: "passed",
    Status.VIOLATED: "violated",
    # Cut off before the rule was broken. That is not proof that it would have been followed.
    Status.OPEN: "undecided",
}


@dataclass(frozen=True, slots=True)
class Summary:
    outcome: Outcome
    without: ArmCount
    with_rule: ArmCount
    undecided: int


def grade_runs(rule: Rule, store: ReplayRepository, llm: Completer, judge_model: str) -> None:
    graded_by = "code" if rule.check else f"{judge_model} {PROMPT_VERSION}"
    runs = store.ungraded(rule.rule_id, graded_by)
    if not runs:
        return
    if rule.check:
        check = parse_check(rule.check)
        grades: Sequence[Grade] = [
            Grade(run.session_id, _GRADES[result.status], result.evidence)
            for run in runs
            for result in [evaluate(check, run.log)]
        ]
    else:
        grades = [
            Grade(
                item.session_id, item.grade, build_payload({"text": item.evidence}).fields["text"]
            )
            for item in judge_runs(rule.text, runs, llm, judge_model)
        ]
    store.save_grades(grades, graded_by)


def summarize(runs: Sequence[GradedRun]) -> Summary:
    """A case counts only if both arms have a clear grade for it."""
    clear = [run for run in runs if run.grade != "undecided"]
    arms = {arm: [run for run in clear if run.arm == arm] for arm in ("without", "with")}
    cases = set.intersection(*({run.candidate_id for run in arm} for arm in arms.values()))
    without, with_rule = (
        ArmCount(sum(run.grade == "passed" for run in arm), len(arm)) for arm in arms.values()
    )
    outcome = decide(len(cases), without, with_rule)
    return Summary(outcome, without, with_rule, len(runs) - len(clear))
