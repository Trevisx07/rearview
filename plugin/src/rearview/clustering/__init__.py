"""Groups corrections that imply the same rule. Needs the cluster extra."""

from rearview.clustering.clusterer import Clusterer, HdbscanClusterer
from rearview.clustering.consolidation import PROMPT_VERSION as CONSOLIDATION_VERSION
from rearview.clustering.consolidation import Consolidator
from rearview.clustering.embedder import Embedder, FastEmbedEmbedder, Matrix
from rearview.clustering.identity import match_clusters
from rearview.clustering.service import ClusteringResult, load_vectors, update_clusters
from rearview.clustering.sweep import SweepRow, loosest_safe_limit, sweep_limits

__all__ = [
    "CONSOLIDATION_VERSION",
    "Clusterer",
    "ClusteringResult",
    "Consolidator",
    "Embedder",
    "FastEmbedEmbedder",
    "HdbscanClusterer",
    "Matrix",
    "SweepRow",
    "load_vectors",
    "loosest_safe_limit",
    "match_clusters",
    "sweep_limits",
    "update_clusters",
]
