"""Decides which new cluster is which old one."""

from collections.abc import Mapping, Sequence

_MIN_SHARE_OF_OLD = 0.5


def match_clusters(
    new: Sequence[frozenset[str]], old: Mapping[int, frozenset[str]]
) -> list[int | None]:
    """Give each new cluster the id of the old one it continues, or None.

    A new cluster continues an old one if it holds at least half of its members. The largest
    overlap is served first, so when clusters merge or split the bigger part keeps the id.
    """
    overlaps = [
        (len(members & known), len(members & known) / len(members | known), cluster_id, position)
        for position, members in enumerate(new)
        for cluster_id, known in old.items()
        if known and len(members & known) >= _MIN_SHARE_OF_OLD * len(known)
    ]
    matched: list[int | None] = [None] * len(new)
    taken: set[int] = set()
    for _, _, cluster_id, position in sorted(overlaps, key=lambda o: (-o[0], -o[1], o[2], o[3])):
        if matched[position] is None and cluster_id not in taken:
            matched[position] = cluster_id
            taken.add(cluster_id)
    return matched
