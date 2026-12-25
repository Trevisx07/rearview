"""Embeds new rules, clusters all of them and keeps cluster ids stable."""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from rearview.clustering.clusterer import Clusterer
from rearview.clustering.consolidation import Consolidator, place_rules
from rearview.clustering.embedder import Embedder, Matrix
from rearview.clustering.identity import match_clusters
from rearview.storage.clusters import ClusterMember, ClusterRepository, ClusterUpdate, Correction


@dataclass(frozen=True, slots=True)
class ClusteringResult:
    corrections: int
    clusters: int
    unclustered: int
    added_by_model: int


def update_clusters(
    repository: ClusterRepository,
    embedder: Embedder,
    clusterer: Clusterer,
    consolidator: Consolidator,
    min_cluster_size: int,
) -> ClusteringResult:
    corrections = repository.corrections()
    rules = [correction.rule for correction in corrections]
    vectors = load_vectors(repository, embedder, rules)
    labels = clusterer.cluster(vectors)
    medoids = [_medoid(corrections, vectors, rows) for rows in _rows_by_label(labels).values()]
    loose = list(dict.fromkeys(r for r, label in zip(rules, labels, strict=True) if label < 0))
    placed = place_rules(rules, labels, consolidator.groups(medoids, loose), min_cluster_size)
    final = [placed[row].label if row in placed else label for row, label in enumerate(labels)]

    groups = list(_rows_by_label(final).values())
    ids = match_clusters(
        [frozenset(corrections[row].candidate_id for row in rows) for rows in groups],
        repository.members(),
    )
    repository.replace_active(
        [
            ClusterUpdate(
                cluster_id=cluster_id,
                medoid_rule=_medoid(corrections, vectors, rows),
                members=[
                    ClusterMember(corrections[row], placed[row].reason if row in placed else "")
                    for row in rows
                ],
            )
            for cluster_id, rows in zip(ids, groups, strict=True)
        ]
    )
    clustered = sum(len(rows) for rows in groups)
    return ClusteringResult(
        len(corrections), len(groups), len(corrections) - clustered, added_by_model=len(placed)
    )


def _rows_by_label(labels: Sequence[int]) -> dict[int, list[int]]:
    groups: dict[int, list[int]] = {}
    for row, label in enumerate(labels):
        if label >= 0:
            groups.setdefault(label, []).append(row)
    return dict(sorted(groups.items()))


def _medoid(corrections: Sequence[Correction], vectors: Matrix, rows: Sequence[int]) -> str:
    """The rule closest to the centre. Ties go to the first in sorted order."""
    members = vectors[rows]
    return corrections[rows[int(np.argmax((members @ members.mean(axis=0)).round(6)))]].rule


def load_vectors(repository: ClusterRepository, embedder: Embedder, texts: Sequence[str]) -> Matrix:
    hashes = {text: hashlib.sha256(text.encode("utf-8", "replace")).hexdigest() for text in texts}
    known = dict(repository.vectors(embedder.model))
    missing = [text for text, text_hash in hashes.items() if text_hash not in known]
    if missing:
        rows = embedder.embed(missing)
        fresh = {hashes[text]: row.tobytes() for text, row in zip(missing, rows, strict=True)}
        repository.save_vectors(embedder.model, embedder.dimension, fresh)
        known.update(fresh)
    data = b"".join(known[hashes[text]] for text in texts)
    return np.frombuffer(data, dtype=np.float32).reshape(len(texts), embedder.dimension)
