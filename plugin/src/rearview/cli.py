"""The command line. Declares the commands and turns errors into messages."""

import argparse
import sqlite3
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from rearview import config, theme
from rearview.clock import parse_since
from rearview.commands import clustering, judging, recording, replaying, rules
from rearview.commands.console import CommandError, paint
from rearview.storage.migrations import SchemaError

_LABEL_SAMPLE = 50


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _build_parser().parse_args(argv)
    command: Callable[[argparse.Namespace], int] = arguments.command
    try:
        return command(arguments)
    except (CommandError, config.ConfigError, SchemaError, sqlite3.Error, OSError) as error:
        print(paint(str(error), theme.RED), file=sys.stderr)
        return 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=config.PRODUCT_NAME,
        description="Find the corrections you keep making to your coding agent.",
    )
    commands = parser.add_subparsers(required=True, metavar="command")

    init = commands.add_parser("init", help="create the local database")
    init.set_defaults(command=recording.init)

    backfill = commands.add_parser("backfill", help="import past sessions from transcripts")
    backfill.add_argument("--project", type=Path, help="only sessions started in this folder")
    backfill.add_argument("--since", type=_since, help="a date or a number of days, such as 7d")
    backfill.add_argument("--dry-run", action="store_true", help="count events, write nothing")
    backfill.set_defaults(command=recording.backfill)

    detect = commands.add_parser("detect", help="find moments that may be corrections")
    detect.set_defaults(command=judging.detect)

    judge = commands.add_parser("judge", help="let a model decide which are corrections")
    judge.add_argument("--limit", type=_positive, help="judge only the newest candidates")
    judge.add_argument("--dry-run", action="store_true", help="show how many calls it would make")
    judge.set_defaults(command=judging.judge)

    label = commands.add_parser("label", help="answer a sample yourself, to check the judge")
    label.add_argument("--count", type=_positive, default=_LABEL_SAMPLE, help="sample size")
    label.add_argument("--change", type=_positive, help="answer this number of the sample again")
    label.set_defaults(command=judging.label)

    evaluation = commands.add_parser("eval", help="measure quality against your labels")
    subjects = evaluation.add_subparsers(required=True, metavar="subject")
    judged = subjects.add_parser("judge", help="precision and recall of the judge")
    judged.set_defaults(command=judging.evaluate_judge)

    cluster = commands.add_parser("cluster", help="group corrections that imply the same rule")
    cluster.add_argument(
        "--consolidate", action="store_true", help="also ask a model once which rules match"
    )
    cluster.add_argument(
        "--sweep", action="store_true", help="show what each distance limit would do, then stop"
    )
    cluster.set_defaults(command=clustering.cluster)

    clusters = commands.add_parser("clusters", help="list the groups")
    clusters.set_defaults(command=clustering.clusters)

    propose = commands.add_parser("propose", help="write one rule per group, with a check")
    propose.set_defaults(command=rules.propose)

    replay = commands.add_parser("replay", help="repeat past situations with and without a rule")
    replay.add_argument(
        "--rule", type=_positive, action="append", help="only this rule, can be repeated"
    )
    replay.add_argument("--cases", type=_positive, help="situations per rule")
    replay.add_argument("--runs", type=_positive, help="runs per situation, with and without")
    replay.add_argument("--dry-run", action="store_true", help="show how many calls it would make")
    replay.add_argument("--keep", action="store_true", help="keep the copies of the repositories")
    replay.set_defaults(command=replaying.replay)

    list_rules = commands.add_parser("rules", help="list the rules and what the replays showed")
    list_rules.set_defaults(command=rules.list_rules)

    status = commands.add_parser("status", help="show what each stage has done")
    status.set_defaults(command=recording.status)

    doctor = commands.add_parser("doctor", help="check the environment")
    doctor.set_defaults(command=recording.doctor)
    return parser


def _since(text: str) -> str:
    try:
        return parse_since(text, datetime.now(UTC))
    except (ValueError, OverflowError):
        raise argparse.ArgumentTypeError(f"{text!r}: use 2026-12-01 or 7d") from None


def _positive(text: str) -> int:
    if not text.isdigit() or int(text) < 1:
        raise argparse.ArgumentTypeError(f"{text!r} is not a positive number")
    return int(text)
