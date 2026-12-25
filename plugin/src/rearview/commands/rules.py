"""propose and rules."""

import argparse
import os
from functools import partial

from rearview import config, theme
from rearview.commands.console import data_dir, existing_database, paint, print_note
from rearview.commands.models import make_client, readable_errors
from rearview.commands.reporting import read_report
from rearview.proposals import Gate, Proposer, read_instructions
from rearview.report import wording
from rearview.settings import load_settings
from rearview.storage.moments import session_moments
from rearview.storage.rules import RuleRepository
from rearview.text import plural


def propose(_arguments: argparse.Namespace) -> int:
    home = data_dir()
    settings = load_settings(home)
    with existing_database() as conn, readable_errors():
        repository = RuleRepository(conn)
        user_dir = config.history_dir(home, os.environ)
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
    with existing_database() as conn:
        report = read_report(conn, include_evidence=False)
    if not report.rules:
        print(wording.NO_RULES)
    for rule in sorted(report.rules, key=lambda rule: rule.number):
        print(f"{paint(f'{rule.number:>3}', theme.AMBER)} {rule.text}")
        lines = [wording.describe_scope(rule), wording.describe_result(rule)]
        lines += [wording.describe_cases(rule.evidence), wording.describe_grading(rule.check)]
        lines += [f"Note: {rule.note}"] if rule.note else []
        lines += [rule.decision] if rule.decision else []
        for line in lines:
            print_note(f"    {line}")
    return 0
