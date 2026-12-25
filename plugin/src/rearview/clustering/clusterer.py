"""Finds dense groups of vectors and leaves the rest alone."""

from collections.abc import Sequence
from typing import Protocol

from sklearn.cluster import HDBSCAN

from rearview.clustering.embedder import Matrix

# About 0.82 cosine similarity. Rewordings of one rule are usually closer than this and
# unrelated rules almost never are.
_SINGLE_TOPIC_DISTANCE = 0.6


class Clusterer(Protocol):
    def cluster(self, vectors: Matrix) -> Sequence[int]:
        """Return a group number per row. A negative number means no group."""
        ...


class HdbscanClusterer:
    def __init__(self, min_cluster_size: int) -> None:
        self._min_cluster_size = max(min_cluster_size, 2)

    def cluster(self, vectors: Matrix) -> Sequence[int]:
        if len(vectors) < self._min_cluster_size:
            return [-1] * len(vectors)
        # On unit vectors euclidean distance ranks pairs exactly as cosine distance does.
        size = self._min_cluster_size
        labels = HDBSCAN(min_cluster_size=size, copy=True).fit_predict(vectors)
        if labels.max() < 0:
            # HDBSCAN only reports splits, so one lone topic looks like noise. Allowing a single
            # cluster from the start would instead merge everything when there are several.
            labels = HDBSCAN(
                min_cluster_size=size,
                allow_single_cluster=True,
                cluster_selection_epsilon=_SINGLE_TOPIC_DISTANCE,
                copy=True,
            ).fit_predict(vectors)
        return [int(label) for label in labels]
