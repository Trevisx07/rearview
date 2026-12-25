"""SQLite storage. Callers use these names and never write SQL themselves."""

from rearview.storage.connection import open_database
from rearview.storage.events import EventRepository, WriteResult
from rearview.storage.migrations import SchemaError
from rearview.storage.stats import Stats, read_stats

__all__ = [
    "EventRepository",
    "SchemaError",
    "Stats",
    "WriteResult",
    "open_database",
    "read_stats",
]
