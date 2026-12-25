"""init, backfill, status and doctor."""

import argparse
import os
from pathlib import Path

from rearview import config, theme
from rearview.backfill import (
    BackfillReport,
    DryRunSink,
    discover,
    infer_commits,
    run_backfill,
)
from rearview.commands.console import (
    data_dir,
    existing_database,
    human_size,
    paint,
    print_counts,
    print_note,
)
from rearview.doctor import Tools, installed_version, run_checks
from rearview.judge import PROMPT_VERSION
from rearview.settings import load_settings
from rearview.storage.connection import open_database
from rearview.storage.events import EventRepository
from rearview.storage.git_snapshots import GitSnapshotRepository
from rearview.storage.llm_calls import internal_session_ids
from rearview.storage.stats import StageStats, read_stage_stats, read_stats
from rearview.text import plural


def init(_arguments: argparse.Namespace) -> int:
    path = data_dir() / config.DATABASE_NAME
    existed = path.exists()
    with open_database(path, config.CLI_BUSY_TIMEOUT_MS):
        print(f"{'Database is ready' if existed else 'Created database'}: {path}")
    return 0


def backfill(arguments: argparse.Namespace) -> int:
    home = data_dir()
    projects_dir = config.claude_config_dir(os.environ) / "projects"
    project = str(arguments.project.expanduser().resolve()) if arguments.project else None
    transcripts = list(discover(projects_dir, project, arguments.since))
    if not transcripts:
        print(f"No transcripts found in {projects_dir} for this selection.")
        return 0
    if arguments.dry_run:
        report = run_backfill(transcripts, DryRunSink(), home, arguments.since)
        print(f"Dry run, nothing written. {report.written.added:,} events in {report.files} files.")
    else:
        with open_database(home / config.DATABASE_NAME, config.CLI_BUSY_TIMEOUT_MS) as conn:
            internal = internal_session_ids(conn)
            sink = EventRepository(conn)
            report = run_backfill(transcripts, sink, home, arguments.since, internal)
            inferred = infer_commits(GitSnapshotRepository(conn))
        written = report.written
        print(
            f"Read {report.files} files: {written.added:,} new, {written.known:,} already known, "
            f"{written.replaced:,} live rows replaced."
        )
        print(f"Inferred the git commit for {plural(inferred, 'prompt')}.")
    _print_skipped(report)
    return 0


def _print_skipped(report: BackfillReport) -> None:
    unknown = ", ".join(f"{name} ({count})" for name, count in report.unknown_types.most_common())
    notes = (
        (report.unreadable, f"{plural(report.unreadable, 'unreadable record')} skipped"),
        (report.failed_files, f"{plural(report.failed_files, 'file')} could not be read"),
        (report.internal, f"{plural(report.internal, 'internal session')} skipped"),
        (unknown, f"Unknown record types skipped: {unknown}"),
    )
    for applies, note in notes:
        if applies:
            print_note(note)


def status(_arguments: argparse.Namespace) -> int:
    home = data_dir()
    with existing_database() as conn:
        stats = read_stats(conn)
        stages = read_stage_stats(conn, load_settings(home).judge_model, PROMPT_VERSION)
    print(f"{home / config.DATABASE_NAME}, {human_size(stats.size_bytes)}")
    print(f"\n{paint('Stages', theme.AMBER)}")
    print(
        f"  record   {plural(stats.sessions, 'session')}, {plural(stats.events, 'event')}, "
        f"{stats.truncated:,} with truncated content"
    )
    for line in _stage_lines(stages):
        print(f"  {line}")
    print_counts("By source", stats.by_source)
    print_counts("By event type", stats.by_kind)
    print_counts("By project", stats.by_project)
    return 0


def _stage_lines(stages: StageStats) -> tuple[str, ...]:
    searched = plural(stages.searched_sessions, "searched session")
    return (
        f"detect   {plural(stages.candidates, 'candidate')} in {searched}",
        f"judge    {stages.judged:,} judged, {stages.candidates - stages.judged:,} waiting, "
        f"{plural(stages.corrections, 'correction')}, {stages.with_rule:,} with a rule",
        f"label    {stages.labelled} of {stages.label_sample} answered",
        f"cluster  {plural(stages.clusters, 'cluster')}, {stages.clustered:,} clustered, "
        f"{max(stages.with_rule - stages.clustered, 0):,} unclustered",
        f"propose  {plural(stages.rules, 'rule')}",
        f"replay   {plural(stages.rules_tested, 'rule')} tested in {plural(stages.replays, 'run')}",
        f"usage    {plural(stages.calls, 'model call')}, {stages.tokens:,} tokens, "
        f"${stages.cost_usd:.4f} estimated",
    )


def doctor(_arguments: argparse.Namespace) -> int:
    checks = run_checks(os.environ, Tools(version_of=installed_version), Path.cwd())
    for check in checks:
        label = paint("fix ", theme.RED) if check.fix else paint("ok  ", theme.GREEN)
        print(f"{label}{check.name}: {check.detail}")
        if check.fix:
            print(f"    {check.fix}")
    return 1 if any(check.fix for check in checks) else 0
