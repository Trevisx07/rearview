"""Asks for rules in one call, tests the checks for free and asks once more about failures."""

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
from rearview.proposals.validation import Gate, Trial, try_check
from rearview.redact import redact_text
from rearview.storage.moments import Moment
from rearview.storage.rules import ClusterCase, RuleDraft, RuleRepository

_MAX_ACTIONS = 12
_MAX_CASES_SHOWN = 6

ReadMoments = Callable[[str], Sequence[Moment]]


@dataclass(frozen=True, slots=True)
class ProposalResult:
    proposed: int
    rechecked: int


@dataclass(frozen=True, slots=True)
class _Cluster:
    brief: ClusterBrief
    cases: Sequence[ClusterCase]
    mistakes: Sequence[ActionLog]
    others: Sequence[ActionLog]

    @property
    def projects(self) -> Sequence[str]:
        return sorted({case.project for case in self.cases})


class Proposer:
    """Writes a rule for every cluster without one, and renews checks after the gate changed.

    A rule keeps its number and text for good. Only its check is replaced.
    """

    def __init__(
        self,
        repository: RuleRepository,
        read_moments: ReadMoments,
        read_instructions: Callable[[str], Sequence[InstructionFile]],
        llm: Completer,
        *,
        model: str,
        gate: Gate,
    ) -> None:
        self._repository = repository
        self._read_moments = read_moments
        self._read_instructions = read_instructions
        self._llm = llm
        self._model = model
        self._gate = gate
        self._check_version = f"{PROMPT_VERSION} {gate.min_caught} {gate.max_false_flags}"

    def run(self, min_cluster_size: int) -> ProposalResult:
        rechecked = self._recheck()
        clusters = {
            cluster_id: _load_cluster(self._repository, self._read_moments, cluster_id, typical)
            for cluster_id, typical in self._repository.clusters_without_rule(min_cluster_size)
        }
        if not clusters:
            return ProposalResult(0, rechecked)
        projects = sorted({project for c in clusters.values() for project in c.projects})
        files = {f.path: f for project in projects for f in self._read_instructions(project)}
        drafts = {}
        checks = {}
        for cluster_id, item in self._ask(clusters, list(files.values())).items():
            drafts[cluster_id] = _read_draft(item, clusters[cluster_id], list(files.values()))
            checks[cluster_id] = self._try(item, clusters[cluster_id])
        self._retry(clusters, checks)
        for cluster_id, draft in drafts.items():
            attempts = [trial.attempt for trial in checks[cluster_id]]
            rule_id = self._repository.add(draft, self._model, PROMPT_VERSION)
            self._repository.save_checks(rule_id, attempts, self._check_version)
        return ProposalResult(len(drafts), rechecked)

    def _recheck(self) -> int:
        """The old check is tried again for free. Only if it fails is the model asked."""
        rules = self._repository.rules_to_recheck(self._check_version)
        clusters = {}
        checks: dict[int, list[Trial]] = {}
        for rule in rules:
            loaded = _load_cluster(self._repository, self._read_moments, rule.cluster_id, "")
            brief = replace(loaded.brief, typical_rule=rule.text, fixed_rule=rule.text)
            clusters[rule.cluster_id] = replace(loaded, brief=brief)
            checks[rule.cluster_id] = (
                [self._test(rule.check, loaded)] if rule.check is not None else []
            )
        unsettled = {
            cluster_id: _with_feedback(clusters[cluster_id], trials[-1:])
            for cluster_id, trials in checks.items()
            if not trials or trials[-1].attempt.problem
        }
        if unsettled:
            for cluster_id, item in self._ask(unsettled, ()).items():
                checks[cluster_id] += self._try(item, clusters[cluster_id])
            self._retry({name: clusters[name] for name in unsettled}, checks)
        for rule in rules:
            attempts = [trial.attempt for trial in checks[rule.cluster_id]]
            self._repository.save_checks(rule.rule_id, attempts, self._check_version)
        return len(rules)

    def _retry(self, clusters: Mapping[int, _Cluster], checks: dict[int, list[Trial]]) -> None:
        """One more try for checks that failed, with what went wrong."""
        failed = {
            cluster_id: _with_feedback(cluster, checks[cluster_id][-1:])
            for cluster_id, cluster in clusters.items()
            if checks.get(cluster_id) and checks[cluster_id][-1].attempt.problem
        }
        if failed:
            for cluster_id, item in self._ask(failed, ()).items():
                checks[cluster_id] += self._try(item, clusters[cluster_id])

    def _try(self, item: JsonObject, cluster: _Cluster) -> list[Trial]:
        kind = item.get("check_kind")
        if kind in (None, NO_CHECK):
            return []
        spec: JsonObject = {
            "kind": kind,
            "patterns": item.get("patterns") or [],
            "before": item.get("before") or [],
            "only_after_edit": item.get("only_after_edit") is True,
        }
        return [self._test(spec, cluster)]

    def _test(self, spec: JsonObject, cluster: _Cluster) -> Trial:
        return try_check(spec, cluster.mistakes, cluster.others, cluster.projects, self._gate)

    def _ask(
        self, clusters: Mapping[int, _Cluster], instructions: Sequence[InstructionFile]
    ) -> dict[int, JsonObject]:
        request = LlmRequest(
            purpose="propose",
            model=self._model,
            prompt_version=PROMPT_VERSION,
            items=len(clusters),
            system_prompt=SYSTEM_PROMPT,
            prompt=redact_text(render([c.brief for c in clusters.values()], instructions)),
            schema=SCHEMA,
        )
        items = self._llm.complete(request).get("rules")
        answers: dict[int, JsonObject] = {}
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict) and get_str(item, "rule"):
                cluster_id = item.get("cluster")
                if isinstance(cluster_id, int) and cluster_id in clusters:
                    answers[cluster_id] = item
        return answers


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


def _with_feedback(cluster: _Cluster, last: Sequence[Trial]) -> _Cluster:
    feedback = "\n".join(f"{trial.attempt.spec}. Problem: {trial.feedback}" for trial in last)
    return replace(cluster, brief=replace(cluster.brief, feedback=feedback))


def _read_draft(
    item: JsonObject, cluster: _Cluster, instructions: Sequence[InstructionFile]
) -> RuleDraft:
    projects = cluster.projects
    is_skill = item.get("kind") == "skill"
    line, path = _verify_line(get_str(item, "present_line") or "", instructions)
    return RuleDraft(
        cluster_id=cluster.brief.cluster_id,
        text=" ".join((get_str(item, "rule") or "").split()),
        scope="project" if len(projects) == 1 else "user",
        project=projects[0] if len(projects) == 1 else None,
        kind="skill" if is_skill else "claude_md",
        procedure=(get_str(item, "procedure") or "") if is_skill else "",
        present_line=line,
        present_in=path,
    )


def _verify_line(quote: str, instructions: Sequence[InstructionFile]) -> tuple[str, str]:
    """Believe a quote only if a file really contains it."""
    for file in instructions:
        line = file.find_line(quote)
        if line:
            return line, file.path
    return "", ""
