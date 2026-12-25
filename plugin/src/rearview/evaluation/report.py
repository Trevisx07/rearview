"""Precision and recall with honest uncertainty."""

from collections.abc import Sequence
from dataclasses import dataclass
from math import sqrt

from rearview.storage.labels import EvaluatedCase

_Z_95 = 1.959964


def wilson_interval(successes: int, total: int) -> tuple[float, float]:
    """The 95 percent Wilson score interval. It behaves well for small samples."""
    if total == 0:
        return 0.0, 1.0
    share = successes / total
    spread = _Z_95**2 / total
    centre = share + spread / 2
    margin = _Z_95 * sqrt(share * (1 - share) / total + spread / (4 * total))
    return max(0.0, (centre - margin) / (1 + spread)), min(1.0, (centre + margin) / (1 + spread))


@dataclass(frozen=True, slots=True)
class Proportion:
    successes: int
    total: int

    @property
    def interval(self) -> tuple[float, float]:
        return wilson_interval(self.successes, self.total)


@dataclass(frozen=True, slots=True)
class Scores:
    precision: Proportion
    recall: Proportion


@dataclass(frozen=True, slots=True)
class EvaluationReport:
    """The weighted numbers estimate the whole pool, because the sample favours rare cases."""

    labelled: int
    overall: Scores
    weighted_precision: float | None
    weighted_recall: float | None
    by_heuristic: dict[str, Scores]


def evaluate(cases: Sequence[EvaluatedCase]) -> EvaluationReport:
    names = sorted({name for case in cases for name in case.heuristics})
    hits = sum(case.weight for case in cases if case.label and case.predicted)
    return EvaluationReport(
        labelled=len(cases),
        overall=_score(cases),
        weighted_precision=_ratio(hits, sum(case.weight for case in cases if case.predicted)),
        weighted_recall=_ratio(hits, sum(case.weight for case in cases if case.label)),
        by_heuristic={
            name: _score([case for case in cases if name in case.heuristics]) for name in names
        },
    )


def _score(cases: Sequence[EvaluatedCase]) -> Scores:
    hits = sum(case.label and case.predicted for case in cases)
    return Scores(
        precision=Proportion(hits, sum(case.predicted for case in cases)),
        recall=Proportion(hits, sum(case.label for case in cases)),
    )


def _ratio(part: float, whole: float) -> float | None:
    return part / whole if whole else None
