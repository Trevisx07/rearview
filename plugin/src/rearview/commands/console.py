"""Printing and database access shared by the commands."""

import os
import sqlite3
import sys
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path

from rearview import config, theme
from rearview.detection import rebuild_windows
from rearview.storage.candidates import CandidateRepository
from rearview.storage.connection import open_database
from rearview.storage.redaction import refresh_redaction
from rearview.text import plural

_BYTES_PER_MB = 1024 * 1024


class CommandError(Exception):
    """Something the user can fix. The message says how."""


def data_dir() -> Path:
    return config.resolve_home(os.environ)


@contextmanager
def existing_database() -> Iterator[sqlite3.Connection]:
    home = data_dir()
    path = home / config.DATABASE_NAME
    if not path.exists():
        raise CommandError(
            f"No database yet. Run {config.PRODUCT_NAME} init, then {config.PRODUCT_NAME} backfill."
        )
    if config.is_synthetic(home):
        print_note("Synthetic demo data, not your history.")
    with open_database(path, config.CLI_BUSY_TIMEOUT_MS) as conn:
        repository = CandidateRepository(conn)
        cleaned = refresh_redaction(conn, partial(rebuild_windows, repository))
        if cleaned:
            print_note(f"Applied newer redaction rules to {plural(cleaned, 'stored event')}.")
        yield conn


def is_interactive() -> bool:
    return sys.stdin.isatty()


def confirm(question: str) -> bool:
    """True only if a person types the whole word yes."""
    if not is_interactive():
        raise CommandError("This needs your answer. Run it in a terminal. Nothing was written.")
    try:
        return input(f"{question} Type yes to confirm: ").strip().lower() == "yes"
    except EOFError:
        return False


def paint(text: str, colour: str) -> str:
    return theme.paint(text, colour, enabled=sys.stdout.isatty() and "NO_COLOR" not in os.environ)


def print_note(text: str) -> None:
    print(paint(text, theme.GREY))


def print_counts(title: str, counts: Iterable[tuple[str, int]]) -> None:
    print(f"\n{paint(title, theme.AMBER)}")
    for name, count in counts:
        print(f"{count:>9,}  {name}")


def human_size(size: int) -> str:
    if size < _BYTES_PER_MB:
        return f"{size / 1024:,.0f} KB"
    return f"{size / _BYTES_PER_MB:,.1f} MB"
