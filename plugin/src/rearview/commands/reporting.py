"""report."""

import argparse
import os
import shutil
import sqlite3
import sys
from pathlib import Path

from rearview.clock import now_utc
from rearview.commands.console import data_dir, existing_database
from rearview.judge import PROMPT_VERSION as JUDGE_VERSION
from rearview.replay import PROMPT_VERSION as REPLAY_VERSION
from rearview.report import HtmlRenderer, Renderer, Report, ReportBuilder, TerminalRenderer
from rearview.settings import load_settings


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


def read_report(conn: sqlite3.Connection, *, include_evidence: bool) -> Report:
    builder = ReportBuilder(
        conn,
        load_settings(data_dir()),
        judge_version=JUDGE_VERSION,
        replay_version=REPLAY_VERSION,
        include_evidence=include_evidence,
    )
    return builder.build(created_on=now_utc()[:10])


def _write_private(path: Path, text: str) -> None:
    path.touch(mode=0o600)
    path.write_text(text, encoding="utf-8")
