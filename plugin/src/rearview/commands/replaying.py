"""replay."""

import argparse
import os
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from rearview import config
from rearview.checks import parse_check
from rearview.commands.console import (
    CommandError,
    data_dir,
    existing_database,
    plural,
    print_note,
)
from rearview.commands.models import make_client, readable_errors
from rearview.commands.rule_text import print_cases, print_summary, print_title, reason_to_skip
from rearview.grading import MIN_CASES, Outcome, grade_runs, summarize
from rearview.replay import (
    PROMPT_VERSION,
    ClaudeAgent,
    Experiment,
    GitSandbox,
    RunLimits,
    SandboxError,
    Trial,
    plan,
    select_cases,
)
from rearview.settings import Settings, load_settings
from rearview.storage.git_snapshots import GitSnapshotRepository
from rearview.storage.llm_calls import LlmCallRepository
from rearview.storage.moments import session_moments
from rearview.storage.replays import ReplayRepository
from rearview.storage.rules import Rule, RuleRepository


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
        plans = _plan_runs(
            conn,
            _chosen_rules(rules, arguments.rule),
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


def _chosen_rules(rules: RuleRepository, rule_id: int | None) -> Sequence[Rule]:
    found = [rule for rule in rules.rules() if rule_id in (None, rule.rule_id)]
    if not found:
        known = "" if rule_id is None else f" with number {rule_id}"
        raise CommandError(f"There is no rule{known}. Run {config.PRODUCT_NAME} rules.")
    return found


def _plan_runs(
    conn: sqlite3.Connection,
    rules: Sequence[Rule],
    *,
    cases: int,
    runs: int,
    store: ReplayRepository,
) -> Sequence[_Plan]:
    plans = []
    read_moments = partial(session_moments, conn)
    for rule in rules:
        print_title(rule)
        reason = reason_to_skip(rule)
        if reason:
            print(f"    not replayed: {reason}")
            continue
        usable = select_cases(
            rule, RuleRepository(conn), store, GitSnapshotRepository(conn), read_moments
        )
        print_cases(store.problems(rule.rule_id))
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
        GitSandbox(config.replays_dir(home, os.environ), keep=keep),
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
            print_note(f"    run {number} of {len(item.trials)}, {trial.arm} the rule{note}")
            if not problem:
                rules.mark_tested(rule.rule_id)
    except SandboxError as error:
        raise CommandError(str(error)) from error
