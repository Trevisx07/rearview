"""SQLite storage. Callers use these names and never write SQL themselves."""

from rearview.storage.candidates import Candidate, CandidateRepository
from rearview.storage.clusters import (
    ClusterRepository,
    ClusterSummary,
    ClusterUpdate,
    Correction,
)
from rearview.storage.connection import open_database
from rearview.storage.events import EventRepository, WriteResult
from rearview.storage.git_snapshots import GitSnapshotRepository
from rearview.storage.labels import (
    EvaluatedCase,
    JudgedCandidate,
    LabelRepository,
    SampledCandidate,
)
from rearview.storage.llm_calls import LlmCall, LlmCallRepository, internal_session_ids
from rearview.storage.migrations import SchemaError
from rearview.storage.stats import (
    StageStats,
    Stats,
    category_counts,
    read_stage_stats,
    read_stats,
    signal_counts,
)
from rearview.storage.verdicts import PendingWindow, Verdict, VerdictRepository

__all__ = [
    "Candidate",
    "CandidateRepository",
    "ClusterRepository",
    "ClusterSummary",
    "ClusterUpdate",
    "Correction",
    "EvaluatedCase",
    "EventRepository",
    "GitSnapshotRepository",
    "JudgedCandidate",
    "LabelRepository",
    "LlmCall",
    "LlmCallRepository",
    "PendingWindow",
    "SampledCandidate",
    "SchemaError",
    "StageStats",
    "Stats",
    "Verdict",
    "VerdictRepository",
    "WriteResult",
    "category_counts",
    "internal_session_ids",
    "open_database",
    "read_stage_stats",
    "read_stats",
    "signal_counts",
]
