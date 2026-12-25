"""How rules and replay results are shown."""

from collections import Counter
from collections.abc import Sequence

from rearview import theme
from rearview.commands.console import paint, plural, print_note
from rearview.grading import Outcome, Summary
from rearview.storage.rules import CheckAttempt, Rule, RuleState

_OUTCOME_COLOURS = {Outcome.IMPROVED: theme.GREEN, Outcome.GOT_WORSE: theme.RED}


LEVEL_MEANING = {
    "A": "the repository at the commit",
    "B": "files rebuilt from the transcript",
    "C": "the request alone",
}


def reason_to_skip(rule: Rule) -> str:
    if rule.state is RuleState.REJECTED:
        return "rejected"
    if rule.kind == "skill":
        return "it is a skill"
    # Both arms would contain the rule.
    return f"already present in {rule.present_in}, not followed" if rule.present_in else ""


def describe_check(rule: Rule, attempts: Sequence[CheckAttempt]) -> str:
    """The two numbers of the check in use, or of the best one that failed."""
    if not attempts:
        return "No check could be written"
    shown = attempts[-1] if rule.check else max(attempts, key=lambda item: item.flagged_cases)
    verdict = "Check" if rule.check else "Check refused"
    return (
        f"{verdict}: caught {shown.flagged_cases} of {shown.cases} past mistakes, "
        f"flags {shown.flagged_others} of {shown.others} ordinary turns"
    )


def print_title(rule: Rule) -> None:
    print(f"{paint(f'{rule.rule_id:>3}', theme.AMBER)} {rule.text}")


def print_cases(problems: Counter[str], levels: Counter[str]) -> None:
    reasons = [f"{count} {reason}" for reason, count in problems.most_common() if reason]
    total = sum(problems.values())
    print(f"    {problems['']} of {plural(total, 'case')} can be replayed")
    for level, count in sorted(levels.items()):
        print_note(f"      {count} at level {level}, {LEVEL_MEANING[level]}")
    for reason in reasons:
        print_note(f"      {reason}")


def print_summary(summary: Summary) -> None:
    counts = ""
    if summary.with_rule.runs or summary.without.runs:
        with_rule, without = summary.with_rule, summary.without
        counts = (
            f": {with_rule.passed} of {with_rule.runs} passed with the rule, "
            f"{without.passed} of {without.runs} without"
        )
    undecided = f", {summary.undecided} undecided" if summary.undecided else ""
    if summary.levels:
        names = " and ".join(level.level for level in summary.levels)
        counts += f", at {'mixed levels' if len(summary.levels) > 1 else 'level'} {names}"
    colour = _OUTCOME_COLOURS.get(summary.outcome, theme.GREY)
    print(f"    {paint(summary.outcome, colour)}{counts}{undecided}")
