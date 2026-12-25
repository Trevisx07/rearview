"""Grades finished runs, by code where a check exists, and sums up each rule."""

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass

from rearview.checks import Status, evaluate, parse_check
from rearview.grading.judge import PROMPT_VERSION, judge_runs
from rearview.grading.outcome import ArmCount, Outcome, decide
from rearview.jsontypes import JsonObject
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
class LevelCount:
    """Results at one fidelity level. cases have a clear grade in both arms."""

    level: str
    cases: int
    without: ArmCount
    with_rule: ArmCount


@dataclass(frozen=True, slots=True)
class Summary:
    """levels tells the reader what the total is made of. Several levels are never hidden."""

    outcome: Outcome
    without: ArmCount
    with_rule: ArmCount
    undecided: int
    levels: tuple[LevelCount, ...]

    @property
    def is_improvement(self) -> bool:
        return self.outcome is Outcome.IMPROVED


def grade_runs(rule: Rule, store: ReplayRepository, llm: Completer, judge_model: str) -> None:
    graded_by = (
        f"code {_fingerprint(rule.check)}" if rule.check else f"{judge_model} {PROMPT_VERSION}"
    )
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


def _fingerprint(check: JsonObject) -> str:
    """A changed check grades every run again."""
    return hashlib.sha256(json.dumps(check, sort_keys=True).encode()).hexdigest()[:12]


def summarize(runs: Sequence[GradedRun]) -> Summary:
    clear = [run for run in runs if run.grade != "undecided"]
    total = _count("", clear)
    names = sorted({run.level for run in clear})
    return Summary(
        outcome=decide(total.cases, total.without, total.with_rule),
        without=total.without,
        with_rule=total.with_rule,
        undecided=len(runs) - len(clear),
        levels=tuple(_count(name, [run for run in clear if run.level == name]) for name in names),
    )


def _count(level: str, runs: Sequence[GradedRun]) -> LevelCount:
    arms = [[run for run in runs if run.arm == arm] for arm in ("without", "with")]
    cases = set.intersection(*({run.candidate_id for run in arm} for arm in arms))
    without, with_rule = (
        ArmCount(sum(run.grade == "passed" for run in arm), len(arm)) for arm in arms
    )
    return LevelCount(level, len(cases), without, with_rule)
