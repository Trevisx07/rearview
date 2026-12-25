"""Draws a sample that covers rare heuristics and both verdicts."""

import random
from collections import Counter
from collections.abc import Sequence

from rearview.storage.labels import JudgedCandidate, SampledCandidate

_SEED = 50


def draw_sample(candidates: Sequence[JudgedCandidate], size: int) -> list[SampledCandidate]:
    """Take one candidate from each stratum in turn until the sample is full.

    A stratum is a heuristic plus a verdict. Candidates with several heuristics count under
    the rarest one, which would otherwise hardly appear.
    """
    frequency = Counter(name for candidate in candidates for name in candidate.heuristics)
    strata: dict[str, list[str]] = {}
    for candidate in sorted(candidates, key=lambda c: c.candidate_id):
        rarest = min(candidate.heuristics, key=lambda name: (frequency[name], name))
        verdict = "yes" if candidate.is_correction else "no"
        strata.setdefault(f"{rarest}/{verdict}", []).append(candidate.candidate_id)

    # A fixed seed keeps the sample reproducible. This is not a security use.
    generator = random.Random(_SEED)
    for members in strata.values():
        generator.shuffle(members)
    chosen: dict[str, list[str]] = {name: [] for name in strata}
    remaining = min(size, len(candidates))
    while remaining:
        for name in sorted(strata):
            if remaining and len(chosen[name]) < len(strata[name]):
                chosen[name].append(strata[name][len(chosen[name])])
                remaining -= 1

    sample = [
        SampledCandidate(candidate_id, name, weight=len(strata[name]) / len(members))
        for name, members in sorted(chosen.items())
        for candidate_id in members
    ]
    generator.shuffle(sample)
    return sample
