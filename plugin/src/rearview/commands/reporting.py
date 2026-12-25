"""report and stats."""

import argparse
import os
import shutil
import sqlite3
import sys
from pathlib import Path

from rearview import config
from rearview.clock import now_utc
from rearview.commands.console import CommandError, data_dir, existing_database
from rearview.demo import demo_places
from rearview.judge import PROMPT_VERSION as JUDGE_VERSION
from rearview.replay import PROMPT_VERSION as REPLAY_VERSION
from rearview.report import HtmlRenderer, Renderer, Report, ReportBuilder, TerminalRenderer
from rearview.report.numbers import (
    Table,
    Versions,
    format_markdown,
    format_text,
    read_tables,
)
from rearview.settings import load_settings
from rearview.storage.connection import open_database


def report(arguments: argparse.Namespace) -> int:
    with existing_database() as conn:
        built = read_report(conn, include_evidence=arguments.include_evidence)
    renderer: Renderer
    if not arguments.html:
        use_colour = sys.stdout.isatty() and "NO_COLOR" not in os.environ
        renderer = TerminalRenderer(use_colour, shutil.get_terminal_size().columns)
        print(renderer.render(built), end="")
        return 0
    renderer = HtmlRenderer()
    # Private reports get a name of their own, so that nobody shares one by mistake.
    name = "report-private.html" if built.has_private_content else "report.html"
    path = data_dir() / name
    _write_private(path, renderer.render(built))
    print(f"Wrote {path}. Open it in a browser.")
    return 0


def stats(arguments: argparse.Namespace) -> int:
    """Real history first. The demo has its own database and its own tables."""
    home = data_dir()
    show = format_markdown if arguments.markdown else format_text
    versions = Versions(JUDGE_VERSION, REPLAY_VERSION)
    tables: list[Table] = []
    for folder in (home, demo_places(home).home):
        path = folder / config.DATABASE_NAME
        if path.exists():
            with open_database(path, config.CLI_BUSY_TIMEOUT_MS) as conn:
                is_synthetic = config.is_synthetic(folder)
                tables += read_tables(
                    conn, load_settings(folder), versions, is_synthetic=is_synthetic
                )
    if not tables:
        raise CommandError(f"No database yet. Run {config.PRODUCT_NAME} init.")
    print("\n\n".join(show(table) for table in tables))
    return 0


def read_report(conn: sqlite3.Connection, *, include_evidence: bool) -> Report:
    home = data_dir()
    builder = ReportBuilder(
        conn,
        load_settings(home),
        judge_version=JUDGE_VERSION,
        replay_version=REPLAY_VERSION,
        include_evidence=include_evidence,
        is_synthetic=config.is_synthetic(home),
    )
    return builder.build(created_on=now_utc()[:10])


def _write_private(path: Path, text: str) -> None:
    path.touch(mode=0o600)
    path.write_text(text, encoding="utf-8")
