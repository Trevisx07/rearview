"""The report as text. Every colour stands next to a word that says the same."""

import textwrap
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol

from rearview import theme
from rearview.config import PRODUCT_NAME
from rearview.grading import ArmCount, Outcome
from rearview.report import wording
from rearview.report.model import Evidence, Report, RuleReport

_MAX_WIDTH = 96
_MIN_WIDTH = 40
_INDENT = "     "
_PASSED, _REPEATED = "\u25a0", "\u25a1"
_LABEL_WIDTH = len(wording.WITHOUT)


class Renderer(Protocol):
    def render(self, report: Report) -> str: ...


@dataclass(frozen=True, slots=True)
class TerminalRenderer:
    use_colour: bool
    width: int = 80

    def render(self, report: Report) -> str:
        return "\n".join(self._lines(report)) + "\n"

    def _lines(self, report: Report) -> Iterator[str]:
        numbers = ", ".join(f"{count:,} {label}" for count, label in wording.headline(report))
        yield f"{self._paint(PRODUCT_NAME, theme.AMBER)}  {numbers}"
        if report.is_synthetic:
            yield from self._wrap(wording.SYNTHETIC_NOTICE, "", "")
        if report.has_private_content:
            yield self._paint(wording.PRIVATE, theme.RED)
        if not report.rules:
            yield f"\n{wording.NO_RULES}"
            return
        for rule in report.rules:
            yield ""
            yield from self._rule(rule)
        yield ""
        yield from self._wrap(
            f"{_PASSED} avoided the mistake, {_REPEATED} repeated it. "
            f"{PRODUCT_NAME} report --html explains the methods and shows the evidence.",
            theme.GREY,
            "",
        )

    def _rule(self, rule: RuleReport) -> Iterator[str]:
        number, *rest = self._wrap(rule.text, theme.AMBER)
        yield f"{self._paint(f'{rule.number:>3}', theme.AMBER)}  {number.removeprefix(_INDENT)}"
        yield from rest
        yield from self._wrap(wording.describe_scope(rule), theme.GREY)
        for level in rule.summary.levels if rule.summary else ():
            yield from self._wrap(wording.describe_level(level), theme.GREY)
            improved = rule.summary is not None and rule.summary.is_improvement
            yield self._arm(wording.WITH, level.with_rule, theme.GREEN if improved else None)
            yield self._arm(wording.WITHOUT, level.without, None)
        colour = theme.GREY
        if rule.summary and rule.summary.levels:
            outcomes = {Outcome.IMPROVED: theme.GREEN, Outcome.GOT_WORSE: theme.RED}
            colour = outcomes.get(rule.summary.outcome, "")
        yield from self._wrap(wording.describe_result(rule), colour)
        if rule.summary and rule.summary.undecided:
            yield from self._wrap(wording.describe_undecided(rule.summary), theme.GREY)
        if not rule.summary or not rule.summary.levels:
            yield from self._wrap(wording.describe_cases(rule.evidence), theme.GREY)
        yield from self._wrap(wording.describe_grading(rule.check), theme.GREY)
        if rule.note:
            yield from self._wrap(f"Note: {rule.note}", "")
        if rule.decision:
            yield from self._wrap(rule.decision, "")
        for item in rule.evidence:
            if item.excerpt:
                yield from self._excerpt(item)
        steps = wording.next_step(rule)
        if steps:
            yield from self._wrap(f"Decide: {' or '.join(steps)}", "")

    def _arm(self, label: str, arm: ArmCount, colour: str | None) -> str:
        passed = _PASSED * arm.passed
        cells = self._paint(passed, colour) if colour and passed else passed
        repeated = _REPEATED * (arm.runs - arm.passed)
        cells += self._paint(repeated, theme.RED) if repeated else ""
        return f"{_INDENT}{label:<{_LABEL_WIDTH}}  {cells}  {wording.describe_arm(arm)}"

    def _excerpt(self, item: Evidence) -> Iterator[str]:
        if item.excerpt:
            yield from self._wrap(f"{item.date}, {item.project}", theme.GREY)
            yield from self._wrap(f"Request: {item.excerpt.request}", "", _INDENT + "  ")
            yield from self._wrap(f"Correction: {item.excerpt.correction}", "", _INDENT + "  ")

    def _wrap(self, text: str, colour: str, indent: str = _INDENT) -> list[str]:
        width = max(_MIN_WIDTH, min(self.width, _MAX_WIDTH)) - len(indent)
        lines = textwrap.wrap(text, width, break_on_hyphens=False)
        return [f"{indent}{self._paint(line, colour)}" for line in lines]

    def _paint(self, text: str, colour: str) -> str:
        return theme.paint(text, colour, enabled=self.use_colour and bool(colour))
