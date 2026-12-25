"""How rules and replay results are shown."""

from collections import Counter

from rearview import theme
from rearview.commands.console import paint, plural, print_note
from rearview.grading import Outcome, Summary
from rearview.storage.rules import Rule, RuleState

_OUTCOME_COLOURS = {Outcome.IMPROVED: theme.GREEN, Outcome.GOT_WORSE: theme.RED}


def reason_to_skip(rule: Rule) -> str:
    if rule.state is RuleState.REJECTED:
        return "rejected"
    if rule.kind == "skill":
        return "it is a skill"
    # Both arms would contain the rule.
    return f"already present in {rule.present_in}, not followed" if rule.present_in else ""


def print_title(rule: Rule) -> None:
    print(f"{paint(f'{rule.rule_id:>3}', theme.AMBER)} {rule.text}")


def print_cases(problems: Counter[str]) -> None:
    reasons = [f"{count} {reason}" for reason, count in problems.most_common() if reason]
    total = sum(problems.values())
    print(f"    {problems['']} of {plural(total, 'case')} can be replayed")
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
    colour = _OUTCOME_COLOURS.get(summary.outcome, theme.GREY)
    print(f"    {paint(summary.outcome, colour)}{counts}{undecided}")
