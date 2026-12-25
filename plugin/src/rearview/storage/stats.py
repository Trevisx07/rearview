"""Read-only counts for the status command."""

import sqlite3
from dataclasses import dataclass

Counts = tuple[tuple[str, int], ...]


@dataclass(frozen=True, slots=True)
class Stats:
    sessions: int
    events: int
    truncated: int
    by_source: Counts
    by_kind: Counts
    by_project: Counts
    size_bytes: int


@dataclass(frozen=True, slots=True)
class StageStats:
    """One block per pipeline stage. Verdicts are those of the current model and prompt."""

    searched_sessions: int
    candidates: int
    judged: int
    corrections: int
    with_rule: int
    labelled: int
    label_sample: int
    clusters: int
    clustered: int
    rules: int
    rules_tested: int
    replays: int
    calls: int
    tokens: int
    cost_usd: float


def read_stats(conn: sqlite3.Connection) -> Stats:
    return Stats(
        sessions=_scalar(conn, "SELECT count(*) FROM sessions"),
        events=_scalar(conn, "SELECT count(*) FROM events"),
        truncated=_scalar(conn, "SELECT count(*) FROM events WHERE truncated = 1"),
        by_source=_counts(conn, "SELECT source, count(*) FROM events GROUP BY 1 ORDER BY 2 DESC"),
        by_kind=_counts(conn, "SELECT kind, count(*) FROM events GROUP BY 1 ORDER BY 2 DESC"),
        by_project=_counts(
            conn,
            "SELECT project, count(*) FROM events JOIN sessions USING (session_id)"
            " GROUP BY 1 ORDER BY 2 DESC, 1",
        ),
        size_bytes=_scalar(conn, "PRAGMA page_count") * _scalar(conn, "PRAGMA page_size"),
    )


def read_stage_stats(conn: sqlite3.Connection, model: str, prompt_version: str) -> StageStats:
    judged = conn.execute(
        """
        SELECT count(*), coalesce(sum(is_correction), 0), coalesce(sum(canonical_rule <> ''), 0)
        FROM candidates JOIN verdicts USING (window_hash)
        WHERE model = ? AND prompt_version = ?
        """,
        (model, prompt_version),
    ).fetchone()
    calls = conn.execute(
        """
        SELECT count(*), coalesce(sum(input_tokens + cache_creation_tokens + cache_read_tokens
            + output_tokens), 0), coalesce(sum(cost_usd), 0.0) FROM llm_calls
        """
    ).fetchone()
    return StageStats(
        searched_sessions=_scalar(conn, "SELECT count(*) FROM detected_sessions"),
        candidates=_scalar(conn, "SELECT count(*) FROM candidates"),
        judged=judged[0],
        corrections=judged[1],
        with_rule=judged[2],
        labelled=_scalar(conn, "SELECT count(answer) FROM labels"),
        label_sample=_scalar(conn, "SELECT count(*) FROM labels"),
        clusters=_scalar(conn, "SELECT count(*) FROM clusters WHERE is_active = 1"),
        clustered=_scalar(
            conn,
            "SELECT count(*) FROM cluster_members JOIN clusters USING (cluster_id)"
            " WHERE is_active = 1",
        ),
        rules=_scalar(conn, "SELECT count(*) FROM rules"),
        rules_tested=_scalar(conn, "SELECT count(*) FROM rules WHERE state <> 'proposed'"),
        replays=_scalar(conn, "SELECT count(*) FROM replay_runs WHERE problem = ''"),
        calls=calls[0],
        tokens=calls[1],
        cost_usd=calls[2],
    )


def signal_counts(conn: sqlite3.Connection) -> Counts:
    """Candidates per heuristic. One candidate can count under several."""
    query = "SELECT heuristic, count(*) FROM candidate_signals GROUP BY 1 ORDER BY 2 DESC, 1"
    return _counts(conn, query)


def category_counts(conn: sqlite3.Connection, model: str, prompt_version: str) -> Counts:
    """Corrections per category for the current model and prompt."""
    rows = conn.execute(
        """
        SELECT category, count(*) FROM candidates JOIN verdicts USING (window_hash)
        WHERE model = ? AND prompt_version = ? AND is_correction = 1
        GROUP BY 1 ORDER BY 2 DESC, 1
        """,
        (model, prompt_version),
    )
    return tuple((str(name), int(count)) for name, count in rows)


def _scalar(conn: sqlite3.Connection, query: str) -> int:
    return int(conn.execute(query).fetchone()[0])


def _counts(conn: sqlite3.Connection, query: str) -> Counts:
    return tuple((str(name), int(count)) for name, count in conn.execute(query))
