"""detect, judge, label and eval."""

import argparse
import os
import sqlite3

from rearview import config, theme
from rearview.clock import now_utc
from rearview.commands.console import (
    CommandError,
    data_dir,
    existing_database,
    paint,
    plural,
    print_counts,
    print_note,
)
from rearview.detection import HEURISTICS
from rearview.detection import detect as find_candidates
from rearview.evaluation import LabelSession, Scores, evaluate
from rearview.evaluation.report import Proportion
from rearview.judge import PROMPT_VERSION
from rearview.judge import judge as judge_candidates
from rearview.llm import ClaudeCli, LlmClient
from rearview.settings import load_settings
from rearview.storage.candidates import CandidateRepository
from rearview.storage.labels import LabelRepository
from rearview.storage.llm_calls import LlmCallRepository
from rearview.storage.stats import category_counts, read_stage_stats, signal_counts
from rearview.storage.verdicts import VerdictRepository


def detect(_arguments: argparse.Namespace) -> int:
    with existing_database() as conn:
        result = find_candidates(CandidateRepository(conn), HEURISTICS, now_utc())
        totals = signal_counts(conn)
    print(
        f"Searched {plural(result.sessions, 'new or changed session')}, "
        f"found {plural(result.candidates, 'candidate')} there."
    )
    if result.active_sessions:
        active = plural(result.active_sessions, "session")
        print_note(f"{active} may still be running and will be searched later.")
    print_counts("All candidates by heuristic, one can count twice", totals)
    return 0


def judge(arguments: argparse.Namespace) -> int:
    home = data_dir()
    settings = load_settings(home)
    with existing_database() as conn:
        verdicts = VerdictRepository(conn, settings.judge_model, PROMPT_VERSION)
        if arguments.dry_run:
            waiting = len(verdicts.pending()[: arguments.limit])
            calls = -(-waiting // settings.judge_batch_size)
            print(
                f"{plural(waiting, 'candidate')} to judge with {settings.judge_model}: "
                f"{plural(calls, 'call')} of up to {settings.judge_batch_size} each. "
                f"The limit is {settings.max_calls_per_run} per run."
            )
            return 0
        before = read_stage_stats(conn, settings.judge_model, PROMPT_VERSION)
        transport = ClaudeCli(
            home / config.SCRATCH_DIR_NAME,
            os.environ,
            use_api_key=settings.use_api_key,
            timeout_s=settings.call_timeout_s,
        )
        client = LlmClient(transport, LlmCallRepository(conn), settings.max_calls_per_run)
        result = judge_candidates(verdicts, client, settings.judge_batch_size, arguments.limit)
        after = read_stage_stats(conn, settings.judge_model, PROMPT_VERSION)
        categories = category_counts(conn, settings.judge_model, PROMPT_VERSION)
    print(
        f"Judged {plural(result.judged, 'candidate')} in "
        f"{plural(after.calls - before.calls, 'call')}, {after.tokens - before.tokens:,} tokens."
    )
    if result.unanswered or result.failed_batches:
        print_note(
            f"{plural(result.unanswered, 'case')} without a usable answer and "
            f"{plural(result.failed_batches, 'failed batch')}. Run judge again to retry."
        )
    print_counts("Corrections by category", categories)
    if result.stopped:
        raise CommandError(f"Stopped early: {result.stopped}. Run judge again later to continue.")
    return 0


def label(arguments: argparse.Namespace) -> int:
    with existing_database() as conn:
        labels = _labels(conn)
        if labels.progress() == (0, 0) and not labels.judged():
            raise CommandError(f"Nothing to label. Run {config.PRODUCT_NAME} judge first.")
        print("Answers are saved as you go. Quit at any time and run label again to continue.")
        session = LabelSession(labels, ask=input, show=print)
        if arguments.change is None:
            session.run(arguments.count)
        elif not session.change(arguments.change):
            raise CommandError(f"There is no number {arguments.change} in the sample.")
        done, total = labels.progress()
    print(f"\n{done} of {total} answered.")
    if done == total:
        print(f"Run {config.PRODUCT_NAME} eval judge to see the result.")
    return 0


def evaluate_judge(_arguments: argparse.Namespace) -> int:
    with existing_database() as conn:
        cases = _labels(conn).evaluated()
    if not cases:
        raise CommandError(f"No labelled candidates. Run {config.PRODUCT_NAME} label first.")
    report = evaluate(cases)
    print(f"Judge {PROMPT_VERSION} against {plural(report.labelled, 'human label')}")
    print(paint("\nAll labels, with 95 percent Wilson intervals", theme.AMBER))
    _print_scores(report.overall)
    if report.weighted_precision is not None and report.weighted_recall is not None:
        print_note(
            f"  Weighted to all judged candidates: precision {report.weighted_precision:.2f}, "
            f"recall {report.weighted_recall:.2f}"
        )
    for name, scores in report.by_heuristic.items():
        print(f"\n{paint(name, theme.AMBER)}")
        _print_scores(scores)
    print_note(
        "\nThe sample favours rare heuristics and balances both verdicts. Recall covers "
        "detected candidates only, corrections that no heuristic noticed are not counted."
    )
    return 0


def _labels(conn: sqlite3.Connection) -> LabelRepository:
    return LabelRepository(conn, load_settings(data_dir()).judge_model, PROMPT_VERSION)


def _print_scores(scores: Scores) -> None:
    print(f"  precision  {_describe(scores.precision)}")
    print(f"  recall     {_describe(scores.recall)}")


def _describe(share: Proportion) -> str:
    if share.total == 0:
        return "no cases"
    low, high = share.interval
    value = share.successes / share.total
    return f"{value:.2f}  [{low:.2f} to {high:.2f}]  {share.successes} of {share.total}"
