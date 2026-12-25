"""Puts synthetic sessions with one correction each, and their cluster, into a database."""

import json
import sqlite3
from collections.abc import Sequence
from itertools import count

from factories import make_event
from rearview.models import EventKind, PromptOrigin
from rearview.payload import build_payload
from rearview.storage.candidates import Candidate, CandidateRepository
from rearview.storage.clusters import ClusterMember, ClusterRepository, ClusterUpdate, Correction
from rearview.storage.events import EventRepository
from rearview.storage.verdicts import Verdict, VerdictRepository

_numbers = count(1)


def add_correction(conn: sqlite3.Connection, command: str, project: str, request: str) -> str:
    """One session: an ordinary turn, a request, the mistake, the correction. Returns its id."""
    session = f"session-{next(_numbers)}"
    steps: list[tuple[EventKind, dict[str, str], str | None]] = [
        (EventKind.USER_PROMPT, {"text": "look around"}, None),
        (EventKind.TOOL_SUCCEEDED, {"input": json.dumps({"command": "ls"})}, "Bash"),
        (EventKind.TURN_ENDED, {"text": "Looked."}, None),
        (EventKind.USER_PROMPT, {"text": request}, None),
        (EventKind.TOOL_SUCCEEDED, {"input": json.dumps({"command": command})}, "Bash"),
        (EventKind.TURN_ENDED, {"text": "Done."}, None),
        (EventKind.USER_PROMPT, {"text": "no, use bun"}, None),
    ]
    EventRepository(conn).record(
        [
            make_event(
                record_id=f"{session}-{number}",
                moment_key=f"{session}-{number}",
                session_id=session,
                project=project,
                cwd=project,
                kind=kind,
                occurred_at=f"2026-12-01T10:{number:02}:00.000Z",
                payload=build_payload(fields),
                tool_name=tool,
                prompt_origin=PromptOrigin.HUMAN if kind is EventKind.USER_PROMPT else None,
            )
            for number, (kind, fields, tool) in enumerate(steps)
        ]
    )
    candidate_id = f"{session}-6"
    candidate = Candidate(
        candidate_id, "2026-12-01T10:06:00.000Z", session, session, {"pushback": 1}
    )
    CandidateRepository(conn).replace(session, [candidate], "f")
    verdict = Verdict(session, True, 0.9, "tooling", "used npm", "bun", True, "Use bun, not npm")
    VerdictRepository(conn, "haiku", "v").save([verdict])
    return candidate_id


def add_cluster(
    conn: sqlite3.Connection,
    commands: Sequence[str],
    projects: Sequence[str] = (),
    requests: Sequence[str] = (),
) -> int:
    """A cluster with one correction per command. Earlier clusters stay active."""
    asked = requests or ["add the date library"] * len(commands)
    folders = projects or ["/work/demo"] * len(commands)
    members = [
        ClusterMember(
            Correction(add_correction(conn, command, folder, request), folder, "Use bun"), ""
        )
        for command, folder, request in zip(commands, folders, asked, strict=True)
    ]
    active = [row[0] for row in conn.execute("SELECT cluster_id FROM clusters WHERE is_active")]
    ClusterRepository(conn, "haiku", "v").replace_active(
        [ClusterUpdate(None, "Use bun, not npm", members)]
    )
    marks = ", ".join("?" * len(active))
    conn.execute(f"UPDATE clusters SET is_active = 1 WHERE cluster_id IN ({marks})", active)
    return int(conn.execute("SELECT max(cluster_id) FROM clusters").fetchone()[0])
