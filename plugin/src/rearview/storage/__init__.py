"""SQLite storage. Callers use these names and never write SQL themselves."""

from rearview.storage.candidates import Candidate, CandidateRepository
from rearview.storage.connection import open_database
from rearview.storage.events import EventRepository, WriteResult
from rearview.storage.git_snapshots import GitSnapshotRepository
from rearview.storage.llm_calls import internal_session_ids
from rearview.storage.migrations import SchemaError
from rearview.storage.stats import Stats, read_stats

__all__ = [
    "Candidate",
    "CandidateRepository",
    "EventRepository",
    "GitSnapshotRepository",
    "SchemaError",
    "Stats",
    "WriteResult",
    "internal_session_ids",
    "open_database",
    "read_stats",
]
