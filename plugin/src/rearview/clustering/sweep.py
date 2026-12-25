"""Shows what each distance limit would do, to choose one by a criterion and not by eye."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from rearview.clustering.clusterer import HdbscanClusterer
from rearview.clustering.embedder import Matrix


@dataclass(frozen=True, slots=True)
class SweepRow:
    """chance_members is how many rules fall within the limit of a given rule on average."""

    limit: float
    sizes: tuple[int, ...]
    noise: int
    chance_members: float


def sweep_limits(vectors: Matrix, limits: Sequence[float], min_size: int) -> list[SweepRow]:
    distances = np.linalg.norm(vectors[:, None] - vectors[None], axis=2)
    # Pairs of identical rules are repeats by definition and say nothing about chance.
    pairs = distances[np.triu_indices(len(vectors), 1)]
    pairs = pairs[pairs > 0]
    rows = []
    for limit in limits:
        labels = HdbscanClusterer(min_size, limit).cluster(vectors)
        sizes = Counter(label for label in labels if label >= 0)
        share = float((pairs <= limit).mean()) if len(pairs) else 0.0
        rows.append(
            SweepRow(
                limit=limit,
                sizes=tuple(sorted(sizes.values(), reverse=True)),
                noise=sum(label < 0 for label in labels),
                chance_members=(len(vectors) - 1) * share,
            )
        )
    return rows


def loosest_safe_limit(rows: Sequence[SweepRow]) -> float | None:
    """The loosest limit at which a cluster expects at most one member by chance.

    The bar is strict because a later stage can add members to a cluster but never remove one.
    """
    return max((row.limit for row in rows if row.chance_members <= 1), default=None)
