"""Printing and database access shared by the commands."""

import os
import sqlite3
import sys
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

from rearview import config, theme
from rearview.storage import open_database

_BYTES_PER_MB = 1024 * 1024


class CommandError(Exception):
    """Something the user can fix. The message says how."""


def data_dir() -> Path:
    return config.resolve_home(os.environ)


@contextmanager
def existing_database() -> Iterator[sqlite3.Connection]:
    path = data_dir() / config.DATABASE_NAME
    if not path.exists():
        raise CommandError(f"No database yet. Run {config.PRODUCT_NAME} init.")
    with open_database(path, config.CLI_BUSY_TIMEOUT_MS) as conn:
        yield conn


def paint(text: str, colour: str) -> str:
    return theme.paint(text, colour, enabled=sys.stdout.isatty() and "NO_COLOR" not in os.environ)


def print_note(text: str) -> None:
    print(paint(text, theme.GREY))


def print_counts(title: str, counts: Iterable[tuple[str, int]]) -> None:
    print(f"\n{paint(title, theme.AMBER)}")
    for name, count in counts:
        print(f"{count:>9,}  {name}")


def plural(count: int, noun: str) -> str:
    return f"{count:,} {noun}" if count == 1 else f"{count:,} {noun}s"


def human_size(size: int) -> str:
    if size < _BYTES_PER_MB:
        return f"{size / 1024:,.0f} KB"
    return f"{size / _BYTES_PER_MB:,.1f} MB"
