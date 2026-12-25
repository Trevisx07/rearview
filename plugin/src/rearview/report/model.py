"""Everything a report shows. Renderers read this and nothing else."""

from collections.abc import Sequence
from dataclasses import dataclass

from rearview.grading import Summary


@dataclass(frozen=True, slots=True)
class CheckNumbers:
    """What a code check did on history. It is refused if it missed too much or flagged too much."""

    caught: int
    mistakes: int
    flagged: int
    ordinary: int
    is_used: bool


@dataclass(frozen=True, slots=True)
class Excerpt:
    """Private content, present only if the user asked for it."""

    request: str
    correction: str


@dataclass(frozen=True, slots=True)
class Evidence:
    """One correction behind a rule. level is empty if the case cannot be replayed."""

    date: str
    project: str
    canonical_rule: str
    level: str
    rebuilt_files: int
    remarks: Sequence[str]
    excerpt: Excerpt | None = None


@dataclass(frozen=True, slots=True)
class RuleReport:
    """skipped says why a rule was not replayed, summary is None before the first replay."""

    number: int
    text: str
    state: str
    scope: str
    kind: str
    corrections: int
    note: str
    decision: str
    skipped: str
    check: CheckNumbers | None
    summary: Summary | None
    evidence: Sequence[Evidence]


@dataclass(frozen=True, slots=True)
class Methods:
    model: str
    runs_per_case: int
    replays: int
    invalid_replays: int
    min_caught: float
    max_false_flags: float


@dataclass(frozen=True, slots=True)
class Report:
    created_on: str
    corrections: int
    recurring: int
    rules: Sequence[RuleReport]
    methods: Methods
    is_synthetic: bool = False

    @property
    def tested(self) -> int:
        return sum(1 for rule in self.rules if rule.summary and rule.summary.levels)

    @property
    def improved(self) -> int:
        return sum(1 for rule in self.rules if rule.summary and rule.summary.is_improvement)

    @property
    def has_private_content(self) -> bool:
        return any(item.excerpt for rule in self.rules for item in rule.evidence)
