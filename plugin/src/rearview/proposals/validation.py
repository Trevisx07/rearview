"""Proves a check on history: it must catch the mistakes it was written for and little else."""

from collections.abc import Sequence

from rearview.actions import ActionLog
from rearview.checks import CheckError, Status, evaluate, parse_check
from rearview.jsontypes import JsonObject
from rearview.storage.rules import CheckAttempt

# Ordinary turns that break the rule may be real, unnoticed mistakes, so some are fine. A check
# that flags this share of them does not describe the mistake.
_MAX_SHARE_OF_OTHERS = 0.5
_MIN_CAUGHT = 2


def try_check(
    spec: JsonObject, mistakes: Sequence[ActionLog], others: Sequence[ActionLog]
) -> CheckAttempt:
    """A usable check flags more than half of the original mistakes, and at least two."""
    try:
        check = parse_check(spec)
    except CheckError as error:
        return CheckAttempt(spec, cases=len(mistakes), problem=str(error))

    def count(logs: Sequence[ActionLog]) -> int:
        return sum(evaluate(check, log).status is Status.VIOLATED for log in logs)

    caught, alarms = count(mistakes), count(others)
    problem = ""
    if caught < _MIN_CAUGHT or caught * 2 <= len(mistakes):
        problem = f"it flags only {caught} of the {len(mistakes)} original mistakes"
    elif alarms > _MAX_SHARE_OF_OTHERS * len(others):
        problem = f"it also flags {alarms} of {len(others)} ordinary turns"
    return CheckAttempt(spec, caught, len(mistakes), alarms, len(others), problem)
