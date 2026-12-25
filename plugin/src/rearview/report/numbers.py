"""The numbers behind the README, as tables of plain text or Markdown."""

import sqlite3
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from rearview.evaluation import evaluate
from rearview.evaluation.report import Proportion
from rearview.grading import ArmCount, summarize
from rearview.report.wording import LEVEL_MEANING, SYNTHETIC
from rearview.settings import Settings
from rearview.storage.labels import LabelRepository
from rearview.storage.replays import ReplayRepository
from rearview.storage.rules import RuleRepository
from rearview.text import plural


@dataclass(frozen=True, slots=True)
class Table:
    title: str
    columns: Sequence[str]
    rows: Sequence[Sequence[str]]
    note: str


@dataclass(frozen=True, slots=True)
class Versions:
    judge: str
    replay: str


def read_tables(
    conn: sqlite3.Connection, settings: Settings, versions: Versions, *, is_synthetic: bool
) -> Iterator[Table]:
    """Rules from real history go by number, because their text describes private work."""
    source = SYNTHETIC if is_synthetic else "Real history"
    if not is_synthetic:
        yield _judge(LabelRepository(conn, settings.judge_model, versions.judge), source)
    replays = ReplayRepository(conn, settings.replay_model, versions.replay)
    yield _results(RuleRepository(conn), replays, source, shows_text=is_synthetic)
    yield _cost(replays, settings.replay_model, source)


def format_markdown(table: Table) -> str:
    lines = [f"### {table.title}", ""]
    if table.rows:
        rows = (table.columns, ["---"] * len(table.columns), *table.rows)
        lines += [f"| {' | '.join(row)} |" for row in rows]
        lines.append("")
    return "\n".join([*lines, table.note])


def format_text(table: Table) -> str:
    rows = [table.columns, *table.rows] if table.rows else []
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    lines = [
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
        for row in rows
    ]
    return "\n".join([table.title, *lines, table.note])


def _judge(labels: LabelRepository, source: str) -> Table:
    done, total = labels.progress()
    title = f"{source}: how well the judge finds corrections"
    columns = ("Measure", "Value", "95 percent interval", "Cases")
    cases = labels.evaluated()
    if not cases:
        return Table(title, columns, [], "No labels yet.")
    scores = evaluate(cases).overall
    rows = [
        (name, *_share(share))
        for name, share in (("Precision", scores.precision), ("Recall", scores.recall))
    ]
    unfinished = "" if done == total else " The intervals are wide until the rest is answered."
    return Table(
        title,
        columns,
        rows,
        f"Based on {done} of {plural(total, 'planned label')}, answered by hand.{unfinished} "
        "Recall covers only moments that the heuristics noticed.",
    )


def _share(share: Proportion) -> tuple[str, str, str]:
    if not share.total:
        return "none", "none", "0"
    low, high = share.interval
    return (
        f"{share.successes / share.total:.2f}",
        f"{low:.2f} to {high:.2f}",
        f"{share.successes} of {share.total}",
    )


def _results(
    rules: RuleRepository, replays: ReplayRepository, source: str, *, shows_text: bool
) -> Table:
    rows = []
    levels: set[str] = set()
    for rule in rules.rules():
        summary = summarize(replays.graded_runs(rule.rule_id))
        name = (
            f"{rule.rule_id}. {rule.text.replace('|', '/')}"
            if shows_text
            else f"Rule {rule.rule_id}"
        )
        for level in summary.levels:
            levels.add(level.level)
            rows.append(
                (
                    name,
                    f"{level.level}, {plural(level.cases, 'case')}",
                    _count(level.with_rule),
                    _count(level.without),
                    summary.outcome.capitalize(),
                )
            )
    meanings = "; ".join(f"{name}: {LEVEL_MEANING[name]}" for name in sorted(levels))
    note = f"Runs that avoided the mistake. Level {meanings}." if rows else "No replays yet."
    columns = ("Rule", "Level", "With the rule", "Without the rule", "Outcome")
    return Table(f"{source}: replay results", columns, rows, note)


def _count(arm: ArmCount) -> str:
    return f"{arm.passed} of {arm.runs}"


def _cost(replays: ReplayRepository, model: str, source: str) -> Table:
    usage = replays.usage()
    title = f"{source}: cost of one replay"
    columns = ("Replays", "Tokens each", "Of which output", "Estimated cost each")
    if not usage.runs:
        return Table(title, columns, [], "No replays yet.")
    row = (
        f"{usage.runs}",
        f"{usage.tokens_per_run:,}",
        f"{usage.output_tokens_per_run:,}",
        f"${usage.cost_per_run:.2f}",
    )
    return Table(
        title,
        columns,
        [row],
        f"Averages with {model}. Most tokens are repeated reads of the cache.",
    )
