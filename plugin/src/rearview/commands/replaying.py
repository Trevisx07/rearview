"""replay."""

import argparse
import os
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from rearview import config
from rearview.checks import parse_check
from rearview.commands.console import (
    CommandError,
    data_dir,
    existing_database,
    print_note,
)
from rearview.commands.models import make_client, readable_errors
from rearview.commands.rule_text import print_cases, print_summary, print_title
from rearview.grading import MIN_CASES, Outcome, grade_runs, summarize
from rearview.llm import Completer
from rearview.replay import (
    PROMPT_VERSION,
    CaseSelector,
    ClaudeAgent,
    DisposableSandbox,
    Experiment,
    RunLimits,
    SandboxError,
    Trial,
    plan,
)
from rearview.report import reason_to_skip
from rearview.settings import Settings, load_settings
from rearview.storage.llm_calls import LlmCallRepository
from rearview.storage.replays import ReplayRepository
from rearview.storage.rules import Rule, RuleRepository
from rearview.text import plural


@dataclass(frozen=True, slots=True)
class _Plan:
    rule: Rule
    trials: Sequence[Trial]


def replay(arguments: argparse.Namespace) -> int:
    home = data_dir()
    settings = load_settings(home)
    with existing_database() as conn, readable_errors():
        rules = RuleRepository(conn)
        store = ReplayRepository(conn, settings.replay_model, PROMPT_VERSION)
        transcripts = config.history_dir(home, os.environ) / "projects"
        plans = _plan_runs(
            _chosen_rules(rules, arguments.rule),
            CaseSelector(conn, store, transcripts, settings.writer_model),
            None if arguments.dry_run else make_client(conn, home, settings),
            cases=arguments.cases or settings.replay_cases,
            runs=arguments.runs or settings.replay_runs,
            store=store,
        )
        total = sum(len(item.trials) for item in plans)
        by_model = sum(item.rule.check is None for item in plans)
        print(
            f"\nThis needs {plural(total, 'agent run')} with {settings.replay_model} "
            f"and at least {plural(by_model, 'grading call')}."
        )
        if arguments.dry_run:
            return 0
        if total > settings.max_replays_per_run:
            raise CommandError(
                f"The limit is {settings.max_replays_per_run}. Choose one rule with --rule, "
                "use fewer --cases or --runs, or raise max_replays_per_run."
            )
        experiment = _make_experiment(conn, home, settings, store, keep=arguments.keep)
        for item in plans:
            _run_plan(item, experiment, rules)
            llm = make_client(conn, home, settings)
            grade_runs(item.rule, store, llm, settings.writer_model)
            print_summary(summarize(store.graded_runs(item.rule.rule_id)))
    return 0


def _chosen_rules(rules: RuleRepository, wanted: Sequence[int] | None) -> Sequence[Rule]:
    found = {rule.rule_id: rule for rule in rules.rules()}
    unknown = [str(number) for number in wanted or () if number not in found]
    if unknown or not found:
        known = f" with number {', '.join(unknown)}" if unknown else ""
        raise CommandError(f"There is no rule{known}. Run {config.PRODUCT_NAME} rules.")
    return [found[number] for number in wanted or found]


def _plan_runs(
    rules: Sequence[Rule],
    selector: CaseSelector,
    llm: Completer | None,
    *,
    cases: int,
    runs: int,
    store: ReplayRepository,
) -> Sequence[_Plan]:
    plans = []
    for rule in rules:
        print_title(rule)
        reason = reason_to_skip(rule)
        if reason:
            print(f"    not replayed: {reason}")
            continue
        usable = selector.select(rule, llm)
        print_cases(store.problems(rule.rule_id), store.levels(rule.rule_id))
        if len(usable) < MIN_CASES:
            print(f"    {Outcome.NOT_ENOUGH_CASES}")
            continue
        plans.append(_Plan(rule, plan(rule.rule_id, usable[:cases], runs, store)))
    return plans


def _make_experiment(
    conn: sqlite3.Connection, home: Path, settings: Settings, store: ReplayRepository, *, keep: bool
) -> Experiment:
    limits = RunLimits(
        settings.replay_max_turns, settings.replay_timeout_s, settings.replay_budget_usd
    )
    return Experiment(
        store,
        LlmCallRepository(conn),
        DisposableSandbox(config.replays_dir(home, os.environ), keep=keep),
        ClaudeAgent(os.environ, settings.replay_model, limits, use_api_key=settings.use_api_key),
        settings.replay_parallel,
    )


def _run_plan(item: _Plan, experiment: Experiment, rules: RuleRepository) -> None:
    rule = item.rule
    print()
    print_title(rule)
    check = parse_check(rule.check) if rule.check else None
    progress = experiment.run(rule.rule_id, rule.text, check, item.trials)
    try:
        for number, (trial, problem) in enumerate(progress, start=1):
            note = f", not counted: {problem}" if problem else ""
            place = f"run {number} of {len(item.trials)}, level {trial.case.level}"
            print_note(f"    {place}, {trial.arm} the rule{note}")
            if not problem:
                rules.mark_tested(rule.rule_id)
    except SandboxError as error:
        raise CommandError(str(error)) from error
