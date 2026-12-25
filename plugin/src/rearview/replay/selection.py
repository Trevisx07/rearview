"""Finds the cases of a rule that can be repeated and stores why the others cannot."""

from collections.abc import Callable, Sequence

from rearview.checks import parse_check
from rearview.git_state import GitPrecision
from rearview.history import find_mistake
from rearview.replay.cases import ReplayCase, assess
from rearview.storage.git_snapshots import GitSnapshotRepository
from rearview.storage.moments import Moment
from rearview.storage.replays import ReplayRepository, StoredCase
from rearview.storage.rules import Rule, RuleRepository


def select_cases(
    rule: Rule,
    rules: RuleRepository,
    store: ReplayRepository,
    snapshots: GitSnapshotRepository,
    read_moments: Callable[[str], Sequence[Moment]],
) -> Sequence[ReplayCase]:
    """Replayable cases, those with an exactly known commit first, then the newest."""
    check = parse_check(rule.check) if rule.check else None
    cases = []
    for item in rules.cases(rule.cluster_id):
        moments = read_moments(item.session_id)
        mistake = find_mistake(moments, item.candidate_id)
        asked_at = mistake.request.occurred_at if mistake else ""
        state = snapshots.state_at(item.session_id, asked_at) if asked_at else None
        hidden = store.possible_corrections(item.session_id)
        cases.append(assess(item, moments, state, check, hidden))
    store.save_cases(rule.rule_id, [_to_stored(case) for case in cases])
    usable = [case for case in cases if case.problem is None]
    return sorted(usable, key=lambda case: case.precision is not GitPrecision.EXACT)


def _to_stored(case: ReplayCase) -> StoredCase:
    source = case.source
    return StoredCase(
        candidate_id=case.candidate_id,
        repo=str(source.repo) if source else "",
        subfolder=source.subfolder if source else "",
        commit=source.commit if source else "",
        branch=source.branch if source else "",
        precision=case.precision.value,
        has_lost_changes=case.has_lost_changes,
        prompt=case.prompt,
        problem=case.problem.value if case.problem else "",
    )
