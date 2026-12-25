"""propose and rules."""

import argparse
import os
from collections.abc import Sequence
from functools import partial

from rearview import config
from rearview.commands.console import data_dir, existing_database, plural
from rearview.commands.models import make_client, readable_errors
from rearview.commands.rule_text import (
    describe_check,
    print_cases,
    print_summary,
    print_title,
    reason_to_skip,
)
from rearview.grading import MIN_CASES, summarize
from rearview.proposals import Gate, Proposer, read_instructions
from rearview.replay import PROMPT_VERSION
from rearview.settings import load_settings
from rearview.storage.moments import session_moments
from rearview.storage.replays import ReplayRepository
from rearview.storage.rules import CheckAttempt, Rule, RuleRepository


def propose(_arguments: argparse.Namespace) -> int:
    home = data_dir()
    settings = load_settings(home)
    with existing_database() as conn, readable_errors():
        repository = RuleRepository(conn)
        user_dir = config.claude_config_dir(os.environ)
        result = Proposer(
            repository,
            partial(session_moments, conn),
            partial(read_instructions, user_dir=user_dir),
            make_client(conn, home, settings),
            model=settings.writer_model,
            gate=Gate(settings.check_min_caught, settings.check_max_false_flags),
        ).run(settings.min_cluster_size)
    print(f"Proposed {plural(result.proposed, 'rule')}.")
    if result.rechecked:
        print(f"Tried the checks of {plural(result.rechecked, 'rule')} again.")
    print(f"Run {config.PRODUCT_NAME} rules to read them.")
    return 0


def list_rules(_arguments: argparse.Namespace) -> int:
    settings = load_settings(data_dir())
    with existing_database() as conn:
        rules = RuleRepository(conn)
        store = ReplayRepository(conn, settings.replay_model, PROMPT_VERSION)
        found = rules.rules()
        if not found:
            print(f"No rules yet. Run {config.PRODUCT_NAME} propose.")
        for rule in found:
            print_title(rule)
            print(f"    {_describe(rule, rules.attempts(rule.rule_id))}")
            if rule.note:
                print(f"    note: {rule.note}")
            reason = reason_to_skip(rule)
            if reason:
                print(f"    not replayed: {reason}")
            problems = store.problems(rule.rule_id)
            if problems:
                print_cases(problems, store.levels(rule.rule_id))
                runs = store.graded_runs(rule.rule_id)
                if runs or problems[""] < MIN_CASES:
                    print_summary(summarize(runs))
                else:
                    print("    not replayed yet")
    return 0


def _describe(rule: Rule, attempts: Sequence[CheckAttempt]) -> str:
    kind = "skill" if rule.kind == "skill" else "line for CLAUDE.md"
    place = "for this user" if rule.scope == "user" else f"for {rule.project}"
    grading = "graded by code" if rule.check else "graded by a model"
    return f"{rule.state}, {kind} {place}, {grading}. {describe_check(rule, attempts)}"
