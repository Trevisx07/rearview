"""Feeds parsed transcripts into a sink and adds up what happened."""

from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path
from typing import Protocol

from rearview.backfill.discovery import Transcript
from rearview.backfill.parser import TranscriptParser
from rearview.config import BACKFILL_BATCH_SIZE
from rearview.models import Event
from rearview.storage.events import WriteResult


class EventSink(Protocol):
    def record(self, events: Iterable[Event]) -> WriteResult: ...


class DryRunSink:
    """Counts what an import would touch without opening a database."""

    def __init__(self) -> None:
        self._seen: set[str] = set()

    def record(self, events: Iterable[Event]) -> WriteResult:
        record_ids = [event.record_id for event in events]
        before = len(self._seen)
        self._seen.update(record_ids)
        added = len(self._seen) - before
        return WriteResult(added=added, known=len(record_ids) - added)


@dataclass(slots=True)
class BackfillReport:
    files: int = 0
    failed_files: int = 0
    internal: int = 0
    written: WriteResult = field(default_factory=WriteResult)
    unreadable: int = 0
    unknown_types: Counter[str] = field(default_factory=Counter)


def run_backfill(
    transcripts: Iterable[Transcript],
    sink: EventSink,
    home: Path,
    since: str | None = None,
    internal_sessions: frozenset[str] = frozenset(),
) -> BackfillReport:
    report = BackfillReport()
    for transcript in transcripts:
        # Judge and replay runs are not user sessions. They work inside the data directory and
        # their session ids are logged, and either sign is enough.
        in_home = Path(transcript.project).is_relative_to(home)
        if in_home or transcript.path.stem in internal_sessions:
            report.internal += 1
            continue
        parser = TranscriptParser(transcript.project)
        try:
            with transcript.path.open("rb") as file:
                events = (e for e in parser.parse(file) if not since or e.occurred_at >= since)
                for batch in _batches(events, BACKFILL_BATCH_SIZE):
                    report.written += sink.record(batch)
            report.files += 1
        except OSError:
            report.failed_files += 1
        report.unreadable += parser.report.unreadable
        report.unknown_types += parser.report.unknown_types
    return report


def _batches(events: Iterator[Event], size: int) -> Iterator[list[Event]]:
    while batch := list(islice(events, size)):
        yield batch
