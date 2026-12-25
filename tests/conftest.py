import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from rearview.config import CLI_BUSY_TIMEOUT_MS
from rearview.storage.connection import open_database


@pytest.fixture
def database_path(tmp_path: Path) -> Path:
    return tmp_path / "home" / "test.db"


@pytest.fixture
def connection(database_path: Path) -> Iterator[sqlite3.Connection]:
    with open_database(database_path, CLI_BUSY_TIMEOUT_MS) as conn:
        yield conn
