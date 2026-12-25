"""The command line. Parses arguments, calls the other modules and prints results."""

import argparse
import os
import sqlite3
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from rearview import config, theme
from rearview.backfill import BackfillReport, DryRunSink, discover, infer_commits, run_backfill
from rearview.clock import parse_since
from rearview.doctor import Tools, installed_version, run_checks
from rearview.storage import (
    EventRepository,
    GitSnapshotRepository,
    SchemaError,
    internal_session_ids,
    open_database,
    read_stats,
)
from rearview.storage.stats import Counts

_BYTES_PER_MB = 1024 * 1024


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _build_parser().parse_args(argv)
    command: Callable[[argparse.Namespace], int] = arguments.command
    try:
        return command(arguments)
    except (config.ConfigError, SchemaError, sqlite3.Error, OSError) as error:
        print(_paint(f"Error: {error}", theme.RED), file=sys.stderr)
        return 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=config.PRODUCT_NAME,
        description="Find the corrections you keep making to your coding agent.",
    )
    commands = parser.add_subparsers(required=True, metavar="command")

    init = commands.add_parser("init", help="create the local database")
    init.set_defaults(command=_init)

    backfill = commands.add_parser("backfill", help="import past sessions from transcripts")
    backfill.add_argument("--project", type=Path, help="only sessions started in this folder")
    backfill.add_argument("--since", type=_since, help="a date or a number of days, such as 7d")
    backfill.add_argument("--dry-run", action="store_true", help="count events, write nothing")
    backfill.set_defaults(command=_backfill)

    status = commands.add_parser("status", help="show what has been recorded")
    status.set_defaults(command=_status)

    doctor = commands.add_parser("doctor", help="check the environment")
    doctor.set_defaults(command=_doctor)
    return parser


def _since(text: str) -> str:
    try:
        return parse_since(text, datetime.now(UTC))
    except (ValueError, OverflowError):
        raise argparse.ArgumentTypeError(f"{text!r}: use 2026-12-01 or 7d") from None


def _database_path() -> Path:
    return config.resolve_home(os.environ) / config.DATABASE_NAME


def _init(_arguments: argparse.Namespace) -> int:
    path = _database_path()
    existed = path.exists()
    with open_database(path, config.CLI_BUSY_TIMEOUT_MS):
        print(f"{'Database is ready' if existed else 'Created database'}: {path}")
    return 0


def _backfill(arguments: argparse.Namespace) -> int:
    path = _database_path()
    projects_dir = config.claude_config_dir(os.environ) / "projects"
    project = str(arguments.project.expanduser().resolve()) if arguments.project else None
    transcripts = list(discover(projects_dir, project, arguments.since))
    if not transcripts:
        print(f"No transcripts found in {projects_dir} for this selection.")
        return 0
    if arguments.dry_run:
        report = run_backfill(transcripts, DryRunSink(), path.parent, arguments.since)
        print(f"Dry run, nothing written. {report.written.added:,} events in {report.files} files.")
    else:
        with open_database(path, config.CLI_BUSY_TIMEOUT_MS) as conn:
            sink = EventRepository(conn)
            internal = internal_session_ids(conn)
            report = run_backfill(transcripts, sink, path.parent, arguments.since, internal)
            inferred = infer_commits(GitSnapshotRepository(conn))
        written = report.written
        print(
            f"Read {report.files} files: {written.added:,} new, {written.known:,} already known, "
            f"{written.replaced:,} live rows replaced."
        )
        print(f"Inferred the git commit for {inferred:,} prompts.")
    _print_skipped(report)
    return 0


def _print_skipped(report: BackfillReport) -> None:
    unknown = ", ".join(f"{name} ({count})" for name, count in report.unknown_types.most_common())
    notes = (
        (report.unreadable, f"{report.unreadable} unreadable records skipped"),
        (report.failed_files, f"{report.failed_files} files could not be read"),
        (report.internal, f"{report.internal} internal sessions skipped"),
        (unknown, f"Unknown record types skipped: {unknown}"),
    )
    for applies, note in notes:
        if applies:
            print(_paint(note, theme.GREY))


def _status(_arguments: argparse.Namespace) -> int:
    path = _database_path()
    if not path.exists():
        print(f"No database yet. Run {config.PRODUCT_NAME} init.", file=sys.stderr)
        return 1
    with open_database(path, config.CLI_BUSY_TIMEOUT_MS) as conn:
        stats = read_stats(conn)
    print(f"{path}, {_human_size(stats.size_bytes)}")
    print(
        f"{stats.sessions:,} sessions, {stats.events:,} events, "
        f"{stats.truncated:,} with truncated content"
    )
    _print_counts("By source", stats.by_source)
    _print_counts("By event type", stats.by_kind)
    _print_counts("By project", stats.by_project)
    return 0


def _print_counts(title: str, counts: Counts) -> None:
    print(f"\n{_paint(title, theme.AMBER)}")
    for name, count in counts:
        print(f"{count:>9,}  {name}")


def _doctor(_arguments: argparse.Namespace) -> int:
    checks = run_checks(os.environ, Tools(version_of=installed_version))
    for check in checks:
        label = _paint("fix ", theme.RED) if check.fix else _paint("ok  ", theme.GREEN)
        print(f"{label}{check.name}: {check.detail}")
        if check.fix:
            print(f"    {check.fix}")
    return 1 if any(check.fix for check in checks) else 0


def _human_size(size: int) -> str:
    if size < _BYTES_PER_MB:
        return f"{size / 1024:,.0f} KB"
    return f"{size / _BYTES_PER_MB:,.1f} MB"


def _paint(text: str, colour: str) -> str:
    return theme.paint(text, colour, enabled=sys.stdout.isatty() and "NO_COLOR" not in os.environ)
