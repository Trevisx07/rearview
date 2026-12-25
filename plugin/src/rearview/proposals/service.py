"""Asks for rules in one call, tests the checks for free and asks once more for the failures."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace

from rearview.actions import ActionLog
from rearview.history import find_mistake, human_turns
from rearview.jsontypes import JsonObject, get_str
from rearview.llm import Completer, LlmRequest
from rearview.proposals.instructions import InstructionFile
from rearview.proposals.prompt import (
    NO_CHECK,
    PROMPT_VERSION,
    SCHEMA,
    SYSTEM_PROMPT,
    CaseBrief,
    ClusterBrief,
    render,
)
from rearview.proposals.validation import try_check
from rearview.redact import redact_text
from rearview.storage.moments import Moment
from rearview.storage.rules import CheckAttempt, ClusterCase, RuleDraft, RuleRepository

_MAX_ACTIONS = 12
_MAX_CASES_SHOWN = 6

ReadMoments = Callable[[str], Sequence[Moment]]


@dataclass(frozen=True, slots=True)
class ProposalResult:
    clusters: int
    proposed: int


@dataclass(frozen=True, slots=True)
class _Cluster:
    brief: ClusterBrief
    cases: Sequence[ClusterCase]
    mistakes: Sequence[ActionLog]
    others: Sequence[ActionLog]


def propose(
    repository: RuleRepository,
    read_moments: ReadMoments,
    read_instructions: Callable[[str], Sequence[InstructionFile]],
    llm: Completer,
    *,
    model: str,
    min_cluster_size: int,
) -> ProposalResult:
    clusters = {
        cluster_id: _load_cluster(repository, read_moments, cluster_id, typical)
        for cluster_id, typical in repository.clusters_without_rule(
            min_cluster_size, PROMPT_VERSION
        )
    }
    if not clusters:
        return ProposalResult(0, 0)
    projects = sorted({case.project for c in clusters.values() for case in c.cases})
    files = {file.path: file for project in projects for file in read_instructions(project)}

    drafts = _ask(llm, model, clusters, list(files.values()))
    failed = {
        cluster_id: _with_feedback(clusters[cluster_id], draft.attempts[-1])
        for cluster_id, draft in drafts.items()
        if draft.attempts and draft.attempts[-1].problem
    }
    if failed:
        # Only the check is replaced. The rule was not the problem.
        for cluster_id, second in _ask(llm, model, failed, ()).items():
            first = drafts[cluster_id]
            drafts[cluster_id] = replace(first, attempts=(*first.attempts, *second.attempts))
    for draft in drafts.values():
        repository.add(draft, model, PROMPT_VERSION)
    return ProposalResult(len(clusters), len(drafts))


def _load_cluster(
    repository: RuleRepository, read_moments: ReadMoments, cluster_id: int, typical: str
) -> _Cluster:
    cases = repository.cases(cluster_id)
    corrected = {case.candidate_id for case in cases}
    mistakes: list[ActionLog] = []
    others: list[ActionLog] = []
    briefs = []
    for case in cases:
        mistake = find_mistake(read_moments(case.session_id), case.candidate_id)
        log = mistake.log if mistake else ActionLog((), finished=False)
        mistakes.append(log)
        briefs.append(
            CaseBrief(
                rule=case.canonical_rule,
                mistake=case.what_agent_did,
                wanted=case.what_user_wanted,
                actions=[action.describe() for action in log.actions[-_MAX_ACTIONS:]],
            )
        )
    for session_id in {case.session_id for case in cases}:
        others += [
            log
            for ended_by, log in human_turns(read_moments(session_id))
            if log.actions and ended_by not in corrected
        ]
    brief = ClusterBrief(cluster_id, typical, briefs[:_MAX_CASES_SHOWN])
    return _Cluster(brief, cases, mistakes, others)


def _with_feedback(cluster: _Cluster, attempt: CheckAttempt) -> _Cluster:
    feedback = f"{attempt.spec}. Problem: {attempt.problem}"
    return replace(cluster, brief=replace(cluster.brief, feedback=feedback))


def _ask(
    llm: Completer,
    model: str,
    clusters: Mapping[int, _Cluster],
    instructions: Sequence[InstructionFile],
) -> dict[int, RuleDraft]:
    request = LlmRequest(
        purpose="propose",
        model=model,
        prompt_version=PROMPT_VERSION,
        items=len(clusters),
        system_prompt=SYSTEM_PROMPT,
        prompt=redact_text(render([c.brief for c in clusters.values()], instructions)),
        schema=SCHEMA,
    )
    items = llm.complete(request).get("rules")
    drafts = {}
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        cluster_id = item.get("cluster")
        text = " ".join((get_str(item, "rule") or "").split())
        if isinstance(cluster_id, int) and cluster_id in clusters and text:
            drafts[cluster_id] = _read_draft(item, text, clusters[cluster_id], instructions)
    return drafts


def _read_draft(
    item: JsonObject, text: str, cluster: _Cluster, instructions: Sequence[InstructionFile]
) -> RuleDraft:
    projects = {case.project for case in cluster.cases}
    is_skill = item.get("kind") == "skill"
    line, path = _verify_line(get_str(item, "present_line") or "", instructions)
    return RuleDraft(
        cluster_id=cluster.brief.cluster_id,
        text=text,
        scope="project" if len(projects) == 1 else "user",
        project=next(iter(projects)) if len(projects) == 1 else None,
        kind="skill" if is_skill else "claude_md",
        procedure=(get_str(item, "procedure") or "") if is_skill else "",
        present_line=line,
        present_in=path,
        attempts=_try(item, cluster),
    )


def _try(item: JsonObject, cluster: _Cluster) -> tuple[CheckAttempt, ...]:
    kind = item.get("check_kind")
    if kind in (None, NO_CHECK):
        return ()
    spec = {
        "kind": kind,
        "patterns": item.get("patterns") or [],
        "before": item.get("before") or [],
        "only_after_edit": item.get("only_after_edit") is True,
    }
    return (try_check(spec, cluster.mistakes, cluster.others),)


def _verify_line(quote: str, instructions: Sequence[InstructionFile]) -> tuple[str, str]:
    """Believe a quote only if a file really contains it."""
    for file in instructions:
        line = file.find_line(quote)
        if line:
            return line, file.path
    return "", ""
