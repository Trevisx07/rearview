"""Text stored before a redaction rule existed must be cleaned without losing human work."""

import json
import sqlite3
from functools import partial

import pytest

from factories import make_event
from rearview.detection import HEURISTICS, detect, rebuild_windows
from rearview.models import EventKind, PromptOrigin
from rearview.redact import REDACTION_VERSION
from rearview.storage.candidates import CandidateRepository
from rearview.storage.events import EventRepository
from rearview.storage.labels import LabelRepository, SampledCandidate
from rearview.storage.redaction import refresh_redaction
from rearview.storage.verdicts import Verdict, VerdictRepository

SECRET = "hunter2"
LATER = "2026-12-24T00:00:00.000Z"


@pytest.fixture
def old_database(connection: sqlite3.Connection) -> sqlite3.Connection:
    """A judged and labelled correction whose text holds a password that was missed."""
    events = [
        make_event(record_id="r1", moment_key="r1", prompt_origin=PromptOrigin.HUMAN),
        make_event(record_id="r2", moment_key="r2", kind=EventKind.TURN_ENDED),
        make_event(record_id="r3", moment_key="r3", prompt_origin=PromptOrigin.HUMAN),
    ]
    EventRepository(connection).record(events)
    payload = json.dumps({"text": f"no, wrong. MARK {SECRET}"})
    connection.execute("UPDATE events SET payload = ? WHERE record_id = 'r3'", (payload,))
    repository = CandidateRepository(connection)
    detect(repository, HEURISTICS, LATER)
    [(old_hash,)] = connection.execute("SELECT window_hash FROM candidates").fetchall()
    verdict = Verdict(old_hash, True, 0.9, "other", f"MARK {SECRET}", "", True, "Use X")
    VerdictRepository(connection, "m", "v").save([verdict])
    labels = LabelRepository(connection, "m", "v")
    labels.save_sample([SampledCandidate("r3", "pushback/yes", 1)])
    labels.answer("r3", "yes")
    # The word MARK stands in for text that only the new rules recognise.
    for table, column in (("events", "payload"), ("candidates", "window")):
        connection.execute(f"UPDATE {table} SET {column} = replace({column}, 'MARK', 'pwd:')")
    connection.execute(
        "UPDATE verdicts SET what_agent_did = replace(what_agent_did, 'MARK', 'pwd:')"
    )
    return connection


def refresh(conn: sqlite3.Connection) -> int:
    return refresh_redaction(conn, partial(rebuild_windows, CandidateRepository(conn)))


def test_secret_is_gone_and_verdict_and_label_stay(old_database: sqlite3.Connection) -> None:
    assert refresh(old_database) == 1
    everything = "\n".join(old_database.iterdump())
    assert SECRET not in everything
    [case] = LabelRepository(old_database, "m", "v").evaluated()
    assert (case.label, case.predicted) == (True, True)
    assert VerdictRepository(old_database, "m", "v").pending() == []


def test_detection_agrees_with_the_refreshed_windows(old_database: sqlite3.Connection) -> None:
    refresh(old_database)
    old_database.execute("DELETE FROM detected_sessions")
    detect(CandidateRepository(old_database), HEURISTICS, LATER)
    assert VerdictRepository(old_database, "m", "v").pending() == []


def test_refresh_runs_once_per_version(old_database: sqlite3.Connection) -> None:
    refresh(old_database)
    assert refresh(old_database) == 0
    row = old_database.execute("SELECT version FROM redaction_state").fetchone()
    assert row[0] == REDACTION_VERSION
