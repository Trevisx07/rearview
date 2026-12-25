"""propose, replay and rules."""

import argparse
import os
import sqlite3
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from rearview import config, theme
from rearview.checks import parse_check
from rearview.commands.console import (
    CommandError,
    data_dir,
    existing_database,
    paint,
    plural,
    print_note,
)
from rearview.commands.models import make_client, readable_errors
from rearview.grading import Outcome, Summary, grade_runs, summarize
from rearview.grading.outcome import MIN_CASES
from rearview.proposals import propose as write_rules
from rearview.proposals import read_instructions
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
from rearview.storage.rules import CheckAttempt, Rule, RuleRepository, RuleState

_OUTCOME_COLOURS = {Outcome.IMPROVED: theme.GREEN, Outcome.GOT_WORSE: theme.RED}


@dataclass(frozen=True, slots=True)
class _Plan:
    rule: Rule
    trials: Sequence[Trial]


def propose(_arguments: argparse.Namespace) -> int:
    home = data_dir()
    settings = load_settings(home)
    with existing_database() as conn, readable_errors():
        repository = RuleRepository(conn)
        user_dir = config.claude_config_dir(os.environ)
        result = write_rules(
            repository,
            partial(session_moments, conn),
            partial(read_instructions, user_dir=user_dir),
            make_client(conn, home, settings),
            model=settings.writer_model,
            min_cluster_size=settings.min_cluster_size,
        )
    print(
        f"Proposed {plural(result.proposed, 'rule')} for "
        f"{plural(result.clusters, 'cluster')} without one."
    )
    if result.proposed:
        print(f"Run {config.PRODUCT_NAME} rules to read them.")
    return 0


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
            _print_summary(summarize(store.graded_runs(item.rule.rule_id)))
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
        _print_title(rule)
        reason = _reason_to_skip(rule)
        if reason:
            print(f"    not replayed: {reason}")
            continue
        usable = select_cases(
            rule, RuleRepository(conn), store, GitSnapshotRepository(conn), read_moments
        )
        _print_cases(store.problems(rule.rule_id))
        if len(usable) < MIN_CASES:
            print(f"    {Outcome.NOT_ENOUGH_CASES}")
            continue
        plans.append(_Plan(rule, plan(rule.rule_id, usable[:cases], runs, store)))
    return plans


def _reason_to_skip(rule: Rule) -> str:
    if rule.state is RuleState.REJECTED:
        return "rejected"
    if rule.kind == "skill":
        return "it is a skill"
    # Both arms would contain the rule.
    return f"already present in {rule.present_in}, not followed" if rule.present_in else ""


def _make_experiment(
    conn: sqlite3.Connection, home: Path, settings: Settings, store: ReplayRepository, *, keep: bool
) -> Experiment:
    limits = RunLimits(
        settings.replay_max_turns, settings.replay_timeout_s, settings.replay_budget_usd
    )
    return Experiment(
        store,
        LlmCallRepository(conn),
        GitSandbox(home / config.REPLAYS_DIR_NAME, keep=keep),
        ClaudeAgent(os.environ, settings.replay_model, limits, use_api_key=settings.use_api_key),
        settings.replay_parallel,
    )


def _run_plan(item: _Plan, experiment: Experiment, rules: RuleRepository) -> None:
    rule = item.rule
    print()
    _print_title(rule)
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


def list_rules(_arguments: argparse.Namespace) -> int:
    settings = load_settings(data_dir())
    with existing_database() as conn:
        rules = RuleRepository(conn)
        store = ReplayRepository(conn, settings.replay_model, PROMPT_VERSION)
        found = rules.rules()
        if not found:
            print(f"No rules yet. Run {config.PRODUCT_NAME} propose.")
        for rule in found:
            _print_title(rule)
            print(f"    {_describe(rule, rules.attempts(rule.rule_id))}")
            reason = _reason_to_skip(rule)
            if reason:
                print(f"    not replayed: {reason}")
            problems = store.problems(rule.rule_id)
            if problems:
                _print_cases(problems)
                _print_summary(summarize(store.graded_runs(rule.rule_id)))
    return 0


def _print_title(rule: Rule) -> None:
    print(f"{paint(f'{rule.rule_id:>3}', theme.AMBER)} {rule.text}")


def _describe(rule: Rule, attempts: Sequence[CheckAttempt]) -> str:
    place = "for this user" if rule.scope == "user" else f"for {rule.project}"
    if rule.check:
        used = attempts[-1]
        grading = (
            f"checked by code, which caught {used.flagged_cases} of {used.cases} past mistakes "
            f"and flags {used.flagged_others} of {used.others} other turns"
        )
    else:
        grading = "graded by a model"
    return f"{rule.state}, {place}, {grading}"


def _print_cases(problems: Counter[str]) -> None:
    reasons = [f"{count} {reason}" for reason, count in problems.most_common() if reason]
    total = sum(problems.values())
    print(f"    {problems['']} of {plural(total, 'case')} can be replayed")
    for reason in reasons:
        print_note(f"      {reason}")


def _print_summary(summary: Summary) -> None:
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
