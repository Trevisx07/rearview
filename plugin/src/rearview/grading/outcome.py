"""Turns pass counts into one plain statement about a rule."""

from dataclasses import dataclass
from enum import StrEnum
from math import comb

MIN_CASES = 2
_MIN_RUNS_PER_ARM = 3
# How likely the difference would be if the rule did nothing. With six runs per arm this accepts
# 6 of 6 against 3 of 6, but not 5 of 6 against 3 of 6.
_MAX_CHANCE = 0.10
_MIN_REPRODUCED = 0.25


class Outcome(StrEnum):
    IMPROVED = "improved"
    NO_CHANGE = "no change"
    GOT_WORSE = "got worse"
    INCONCLUSIVE = "inconclusive"
    NOT_REPRODUCED = "the mistake did not reproduce"
    NOT_ENOUGH_CASES = "not enough replayable cases"


@dataclass(frozen=True, slots=True)
class ArmCount:
    """Runs that avoided the mistake, out of all runs with a clear grade."""

    passed: int
    runs: int


def decide(cases: int, without: ArmCount, with_rule: ArmCount) -> Outcome:
    if cases < MIN_CASES:
        return Outcome.NOT_ENOUGH_CASES
    if min(without.runs, with_rule.runs) < _MIN_RUNS_PER_ARM:
        return Outcome.INCONCLUSIVE
    return _compare(without, with_rule)


def _compare(without: ArmCount, with_rule: ArmCount) -> Outcome:
    if _chance(better=without, worse=with_rule) <= _MAX_CHANCE:
        return Outcome.GOT_WORSE
    if without.runs - without.passed < _MIN_REPRODUCED * without.runs:
        return Outcome.NOT_REPRODUCED
    if _chance(better=with_rule, worse=without) <= _MAX_CHANCE:
        return Outcome.IMPROVED
    # Compared as whole numbers: at most one run apart, also if the arms differ in size.
    difference = with_rule.passed * without.runs - without.passed * with_rule.runs
    is_close = abs(difference) <= max(without.runs, with_rule.runs)
    return Outcome.NO_CHANGE if is_close else Outcome.INCONCLUSIVE


def _chance(*, better: ArmCount, worse: ArmCount) -> float:
    """One-sided Fisher exact test: the chance of a gap at least this large by luck alone."""
    passed, runs = better.passed + worse.passed, better.runs + worse.runs
    most = min(passed, better.runs)
    ways = (
        comb(better.runs, k) * comb(worse.runs, passed - k) for k in range(better.passed, most + 1)
    )
    return sum(ways) / comb(runs, passed)
