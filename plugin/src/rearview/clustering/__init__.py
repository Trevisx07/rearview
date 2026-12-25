"""Groups corrections that imply the same rule. Needs the cluster extra."""

from rearview.clustering.clusterer import Clusterer, HdbscanClusterer
from rearview.clustering.embedder import Embedder, FastEmbedEmbedder, Matrix
from rearview.clustering.identity import match_clusters
from rearview.clustering.service import ClusteringResult, update_clusters

__all__ = [
    "Clusterer",
    "ClusteringResult",
    "Embedder",
    "FastEmbedEmbedder",
    "HdbscanClusterer",
    "Matrix",
    "match_clusters",
    "update_clusters",
]
