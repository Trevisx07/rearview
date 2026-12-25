"""Embeds new rules, clusters all of them and keeps cluster ids stable."""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from rearview.clustering.clusterer import Clusterer
from rearview.clustering.embedder import Embedder, Matrix
from rearview.clustering.identity import match_clusters
from rearview.storage.clusters import ClusterRepository, ClusterUpdate, Correction


@dataclass(frozen=True, slots=True)
class ClusteringResult:
    corrections: int
    clusters: int
    unclustered: int


def update_clusters(
    repository: ClusterRepository, embedder: Embedder, clusterer: Clusterer
) -> ClusteringResult:
    corrections = repository.corrections()
    groups: dict[int, list[int]] = {}
    vectors = _load_vectors(repository, embedder, [c.rule for c in corrections])
    for row, label in enumerate(clusterer.cluster(vectors)):
        if label >= 0:
            groups.setdefault(label, []).append(row)

    members = [[corrections[row] for row in rows] for rows in groups.values()]
    ids = match_clusters(
        [frozenset(member.candidate_id for member in group) for group in members],
        repository.members(),
    )
    repository.replace_active(
        [
            ClusterUpdate(cluster_id, _medoid(group, vectors[rows]), group)
            for cluster_id, group, rows in zip(ids, members, groups.values(), strict=True)
        ]
    )
    clustered = sum(len(rows) for rows in groups.values())
    return ClusteringResult(len(corrections), len(groups), len(corrections) - clustered)


def _medoid(group: Sequence[Correction], vectors: Matrix) -> str:
    """The rule closest to the centre. Ties go to the first in sorted order."""
    return group[int(np.argmax((vectors @ vectors.mean(axis=0)).round(6)))].rule


def _load_vectors(
    repository: ClusterRepository, embedder: Embedder, texts: Sequence[str]
) -> Matrix:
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
