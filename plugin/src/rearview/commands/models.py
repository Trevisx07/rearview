"""Builds the model client that commands share."""

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from rearview import config
from rearview.commands.console import CommandError
from rearview.llm import BudgetExhaustedError, ClaudeCli, LlmClient, LlmError
from rearview.settings import Settings
from rearview.storage.llm_calls import LlmCallRepository


def make_client(conn: sqlite3.Connection, home: Path, settings: Settings) -> LlmClient:
    transport = ClaudeCli(
        home / config.SCRATCH_DIR_NAME,
        os.environ,
        use_api_key=settings.use_api_key,
        timeout_s=settings.call_timeout_s,
    )
    return LlmClient(transport, LlmCallRepository(conn), settings.max_calls_per_run)


@contextmanager
def readable_errors() -> Iterator[None]:
    """Turn a failed model call into a message. Finished work is saved before each call."""
    try:
        yield
    except (LlmError, BudgetExhaustedError) as error:
        raise CommandError(f"Stopped early: {error}. Run the command again to continue.") from error
