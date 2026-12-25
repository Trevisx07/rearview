"""Finds dense groups of vectors and leaves the rest alone."""

from collections.abc import Sequence
from typing import Any, Protocol, TypeAlias

import numpy as np
from numpy.typing import NDArray
from sklearn.cluster import HDBSCAN

from rearview.clustering.embedder import Matrix

Labels: TypeAlias = NDArray[np.int64]

# Counts the point itself, so one close neighbour is enough. Small groups need that.
_MIN_SAMPLES = 2


class Clusterer(Protocol):
    def cluster(self, vectors: Matrix) -> Sequence[int]:
        """Return a group number per row. A negative number means no group."""
        ...


class HdbscanClusterer:
    """max_distance is how far a member may be from the medoid. Settings explain the default."""

    def __init__(self, min_cluster_size: int, max_distance: float) -> None:
        self._min_cluster_size = max(min_cluster_size, 2)
        self._max_distance = max_distance

    def cluster(self, vectors: Matrix) -> Sequence[int]:
        if len(vectors) < self._min_cluster_size:
            return [-1] * len(vectors)
        # On unit vectors euclidean distance ranks pairs exactly as cosine distance does.
        labels = self._fit(vectors, cluster_selection_method="leaf")
        if (labels < 0).all():
            # HDBSCAN only reports splits, so one lone topic looks like noise. Allowing a single
            # cluster from the start would instead merge everything when there are several.
            labels = self._fit(
                vectors, allow_single_cluster=True, cluster_selection_epsilon=self._max_distance
            )
        return self._drop_loose(vectors, labels)

    def _fit(self, vectors: Matrix, **options: Any) -> Labels:
        size = self._min_cluster_size
        model = HDBSCAN(min_cluster_size=size, min_samples=_MIN_SAMPLES, copy=True, **options)
        labels: Labels = model.fit_predict(vectors)
        return labels

    def _drop_loose(self, vectors: Matrix, labels: Labels) -> Sequence[int]:
        """Keep only members close to the medoid. HDBSCAN also groups rules that are merely
        less far apart than the rest, and those do not share a mistake."""
        kept = [-1] * len(labels)
        for label in sorted(set(labels.tolist()) - {-1}):
            rows = np.flatnonzero(labels == label)
            distances = np.linalg.norm(vectors[rows, None] - vectors[None, rows], axis=2)
            medoid = distances.sum(axis=1).argmin()
            close = rows[distances[medoid] <= self._max_distance]
            if len(close) >= self._min_cluster_size:
                for row in close:
                    kept[row] = label
        return kept
