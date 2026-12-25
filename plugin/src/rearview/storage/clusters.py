"""Stores vectors and clusters."""

import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from rearview.storage.connection import transaction


@dataclass(frozen=True, slots=True)
class Correction:
    candidate_id: str
    project: str
    rule: str


@dataclass(frozen=True, slots=True)
class ClusterMember:
    """reason says why the model added this member. It is empty if distance did."""

    correction: Correction
    reason: str


@dataclass(frozen=True, slots=True)
class ClusterUpdate:
    """cluster_id is None for a cluster that has not been seen before."""

    cluster_id: int | None
    medoid_rule: str
    members: Sequence[ClusterMember]


@dataclass(frozen=True, slots=True)
class ClusterSummary:
    cluster_id: int
    medoid_rule: str
    size: int
    added_by_model: int
    first_at: str
    last_at: str
    projects: tuple[tuple[str, int], ...]


class ClusterRepository:
    def __init__(self, conn: sqlite3.Connection, model: str, prompt_version: str) -> None:
        self._conn = conn
        self._judge = (model, prompt_version)

    def corrections(self) -> Sequence[Correction]:
        """Corrections that imply a rule, in an order that does not depend on when they came."""
        rows = self._conn.execute(
            """
            SELECT candidate_id, project, canonical_rule
            FROM candidates JOIN verdicts USING (window_hash) JOIN sessions USING (session_id)
            WHERE model = ? AND prompt_version = ?
              AND is_correction = 1 AND generalizable = 1 AND canonical_rule <> ''
            ORDER BY canonical_rule, candidate_id
            """,
            self._judge,
        )
        return [Correction(*row) for row in rows]

    def vectors(self, model: str) -> Mapping[str, bytes]:
        query = "SELECT text_hash, vector FROM embeddings WHERE model = ?"
        return dict(self._conn.execute(query, (model,)))

    def save_vectors(self, model: str, dimension: int, vectors: Mapping[str, bytes]) -> None:
        with transaction(self._conn):
            self._conn.executemany(
                "INSERT OR REPLACE INTO embeddings VALUES (?, ?, ?, ?)",
                [(text_hash, model, dimension, vector) for text_hash, vector in vectors.items()],
            )

    def members(self) -> Mapping[int, frozenset[str]]:
        """Members of every cluster ever found, active or not."""
        found: dict[int, set[str]] = {}
        for cluster_id, candidate_id in self._conn.execute(
            "SELECT cluster_id, candidate_id FROM cluster_members"
        ):
            found.setdefault(cluster_id, set()).add(candidate_id)
        return {cluster_id: frozenset(members) for cluster_id, members in found.items()}

    def replace_active(self, updates: Sequence[ClusterUpdate]) -> None:
        """Make these the active clusters. Others become inactive but keep their members."""
        with transaction(self._conn):
            self._conn.execute("UPDATE clusters SET is_active = 0")
            for update in updates:
                self._save(update)

    def _save(self, update: ClusterUpdate) -> None:
        cluster_id = self._conn.execute(
            """
            INSERT INTO clusters VALUES (?, ?, 1)
            ON CONFLICT (cluster_id) DO UPDATE SET
                medoid_rule = excluded.medoid_rule, is_active = 1
            RETURNING cluster_id
            """,
            (update.cluster_id, update.medoid_rule),
        ).fetchone()[0]
        for table in ("cluster_members", "cluster_projects"):
            self._conn.execute(f"DELETE FROM {table} WHERE cluster_id = ?", (cluster_id,))
        projects: dict[str, int] = {}
        for member in update.members:
            project = member.correction.project
            projects[project] = projects.get(project, 0) + 1
        self._conn.executemany(
            "INSERT INTO cluster_members VALUES (?, ?, ?)",
            [(cluster_id, m.correction.candidate_id, m.reason) for m in update.members],
        )
        self._conn.executemany(
            "INSERT INTO cluster_projects VALUES (?, ?, ?)",
            [(cluster_id, project, count) for project, count in projects.items()],
        )

    def active(self) -> Sequence[ClusterSummary]:
        """Active clusters, largest first."""
        rows = self._conn.execute(
            """
            SELECT cluster_id, medoid_rule, count(*), sum(reason <> ''),
                min(occurred_at), max(occurred_at)
            FROM clusters JOIN cluster_members USING (cluster_id)
            JOIN candidates USING (candidate_id)
            WHERE is_active = 1
            GROUP BY cluster_id ORDER BY count(*) DESC, cluster_id
            """
        ).fetchall()
        return [
            ClusterSummary(
                cluster_id=row[0],
                medoid_rule=row[1],
                size=row[2],
                added_by_model=row[3],
                first_at=row[4],
                last_at=row[5],
                projects=self._projects(row[0]),
            )
            for row in rows
        ]

    def _projects(self, cluster_id: int) -> tuple[tuple[str, int], ...]:
        rows = self._conn.execute(
            """
            SELECT project, corrections FROM cluster_projects WHERE cluster_id = ?
            ORDER BY corrections DESC, project
            """,
            (cluster_id,),
        )
        return tuple((row[0], row[1]) for row in rows)
