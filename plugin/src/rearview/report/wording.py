"""The sentences every surface shares, so that no two of them disagree."""

from collections import Counter
from collections.abc import Sequence

from rearview.config import PRODUCT_NAME
from rearview.grading import ArmCount, LevelCount, Summary
from rearview.report.model import CheckNumbers, Evidence, Methods, Report, RuleReport
from rearview.text import plural

WITH = "with the rule"
WITHOUT = "without the rule"
PRIVATE = "Contains private content: excerpts of your own messages. Do not share this report."
SYNTHETIC = "Synthetic demo"
SYNTHETIC_NOTICE = (
    "Synthetic demo data. The project, the sessions and the corrections are made up. "
    "Only the replays are real runs."
)
NO_RULES = f"No rules yet. Run {PRODUCT_NAME} propose."
LEVEL_MEANING = {
    "A": "the repository at the exact commit",
    "B": "files rebuilt from the transcript",
    "C": "the request alone, without project files",
}


def headline(report: Report) -> Sequence[tuple[int, str]]:
    return (
        (report.corrections, f"{_noun(report.corrections, 'correction')} found"),
        (report.recurring, f"recurring {_noun(report.recurring, 'mistake')}"),
        (report.tested, f"{_noun(report.tested, 'rule')} replayed"),
        (report.improved, f"{_noun(report.improved, 'rule')} that helped"),
    )


def _noun(count: int, noun: str) -> str:
    return plural(count, noun).split(" ", 1)[1]


def describe_scope(rule: RuleReport) -> str:
    seen = f"seen in {plural(rule.corrections, 'correction')}"
    return f"{rule.state.capitalize()} {rule.kind} for {rule.scope}, {seen}"


def describe_level(level: LevelCount) -> str:
    meaning = LEVEL_MEANING[level.level]
    return f"Level {level.level}, {meaning}, {plural(level.cases, 'case')}"


def describe_arm(arm: ArmCount) -> str:
    return f"{arm.passed} of {arm.runs} avoided it"


def describe_result(rule: RuleReport) -> str:
    """The outcome with the level it holds for."""
    if rule.skipped:
        return f"Not replayed: {rule.skipped}"
    if rule.summary is None:
        return "Not replayed yet"
    levels = [level.level for level in rule.summary.levels]
    if not levels:
        return rule.summary.outcome.capitalize()
    place = f"mixed levels {' and '.join(levels)}" if len(levels) > 1 else f"level {levels[0]}"
    return f"{rule.summary.outcome.capitalize()}, at {place}"


def describe_cases(evidence: Sequence[Evidence]) -> str:
    """How much of the evidence can be replayed, and how faithfully."""
    levels = Counter(item.level for item in evidence if item.level)
    text = f"{levels.total()} of {plural(len(evidence), 'case')} can be replayed"
    places = [f"{count} at level {level}" for level, count in sorted(levels.items())]
    return f"{text}: {', '.join(places)}" if places else text


def describe_undecided(summary: Summary) -> str:
    return f"{plural(summary.undecided, 'run')} could not be graded and is left out."


def describe_grading(check: CheckNumbers | None) -> str:
    if check is None:
        return "Graded by a model. No code check could be written."
    numbers = (
        f"it caught {check.caught} of {check.mistakes} past mistakes and flagged "
        f"{check.flagged} of {check.ordinary} ordinary turns"
    )
    if check.is_used:
        return f"Graded by code: {numbers}."
    return f"Graded by a model. The code check was refused: {numbers}."


def describe_case(item: Evidence) -> str:
    level = f"Level {item.level}" if item.level else "Not replayable"
    files = f", {plural(item.rebuilt_files, 'file')} rebuilt" if item.rebuilt_files else ""
    remarks = f". {'. '.join(remark.capitalize() for remark in item.remarks)}"
    return f"{level}{files}{remarks if item.remarks else ''}"


def next_step(rule: RuleReport) -> Sequence[str]:
    """Commands that decide about a rule, none once it is decided."""
    if rule.state in ("accepted", "rejected"):
        return ()
    return tuple(f"{PRODUCT_NAME} {word} {rule.number}" for word in ("accept", "reject"))


def describe_methods(methods: Methods) -> Sequence[str]:
    invalid = (
        f" {plural(methods.invalid_replays, 'more run')} failed for technical reasons and "
        "do not count."
        if methods.invalid_replays
        else ""
    )
    return (
        "Each case is a moment from your history where you corrected the agent. The original "
        "request was given to a fresh agent several times, half of the runs with the rule in "
        "CLAUDE.md and half without. A run passes if it avoids the mistake.",
        f"Replays used {methods.model}, up to {methods.runs_per_case} runs per case with the rule "
        f"and as many without, {plural(methods.replays, 'run')} in total.{invalid}",
        *(f"Level {name}: {meaning}." for name, meaning in LEVEL_MEANING.items()),
        "Lower levels resemble the original situation less. Counts from different levels are "
        "shown apart.",
        f"A code check grades a rule only if it catches at least {methods.min_caught:.0%} of the "
        f"past mistakes and flags at most {methods.max_false_flags:.0%} of ordinary turns. "
        "Otherwise a model grades the runs without being told which had the rule.",
        "Improved and got worse mean that a gap this large would appear by luck in at most 1 of "
        "10 tries. Inconclusive means that the runs differ, but too few of them to rule out luck.",
        "The mistake did not reproduce means that the agent mostly avoided it without the rule, "
        "so nothing could be shown.",
    )
