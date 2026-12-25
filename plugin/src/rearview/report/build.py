"""Collects a report from the database."""

import sqlite3
from collections.abc import Sequence
from pathlib import PurePath

from rearview.grading import MIN_CASES, Outcome, summarize
from rearview.history import find_mistake
from rearview.redact import redact_text
from rearview.report.model import CheckNumbers, Evidence, Excerpt, Methods, Report, RuleReport
from rearview.settings import Settings
from rearview.storage.moments import session_moments
from rearview.storage.replays import ReplayRepository
from rearview.storage.rules import CheckAttempt, ClusterCase, Rule, RuleRepository, RuleState
from rearview.storage.stats import read_stage_stats

_MAX_EXCERPT = 600
# Most informative first. Within one outcome, the clearer gap and the larger cluster lead.
_STRENGTH = (
    Outcome.IMPROVED,
    Outcome.GOT_WORSE,
    Outcome.NO_CHANGE,
    Outcome.NOT_REPRODUCED,
    Outcome.INCONCLUSIVE,
    Outcome.NOT_ENOUGH_CASES,
)


class ReportBuilder:
    def __init__(
        self,
        conn: sqlite3.Connection,
        settings: Settings,
        *,
        judge_version: str,
        replay_version: str,
        include_evidence: bool,
        is_synthetic: bool,
    ) -> None:
        self._conn = conn
        self._settings = settings
        self._judge_version = judge_version
        self._include_evidence = include_evidence
        self._is_synthetic = is_synthetic
        self._rules = RuleRepository(conn)
        self._replays = ReplayRepository(conn, settings.replay_model, replay_version)

    def build(self, created_on: str) -> Report:
        stats = read_stage_stats(self._conn, self._settings.judge_model, self._judge_version)
        usage = self._replays.usage()
        return Report(
            created_on=created_on,
            corrections=stats.corrections,
            recurring=stats.clusters,
            rules=sorted(map(self._build_rule, self._rules.rules()), key=_weakness),
            methods=Methods(
                self._settings.replay_model,
                self._settings.replay_runs,
                usage.runs,
                usage.invalid_runs,
                self._settings.check_min_caught,
                self._settings.check_max_false_flags,
            ),
            is_synthetic=self._is_synthetic,
        )

    def _build_rule(self, rule: Rule) -> RuleReport:
        cases = self._rules.cases(rule.cluster_id)
        runs = self._replays.graded_runs(rule.rule_id)
        problems = self._replays.problems(rule.rule_id)
        lacks_cases = bool(problems) and problems[""] < MIN_CASES
        return RuleReport(
            number=rule.rule_id,
            text=rule.text,
            state=rule.state,
            scope="all your projects" if rule.scope == "user" else _name(rule.project or ""),
            kind="skill" if rule.kind == "skill" else "rule",
            corrections=len(cases),
            note=rule.note,
            decision=_describe_decision(rule),
            skipped="" if runs else reason_to_skip(rule),
            check=pick_check(rule, self._rules.attempts(rule.rule_id)),
            summary=summarize(runs) if runs or lacks_cases else None,
            evidence=self._build_evidence(rule, cases),
        )

    def _build_evidence(self, rule: Rule, cases: Sequence[ClusterCase]) -> Sequence[Evidence]:
        known = self._replays.stored_cases(rule.rule_id)
        items = []
        for case in sorted(cases, key=lambda case: case.occurred_at, reverse=True):
            stored = known.get(case.candidate_id)
            remarks = [stored.problem, *stored.caveats] if stored else ["Not looked at yet"]
            items.append(
                Evidence(
                    date=case.occurred_at[:10],
                    project=_name(case.project),
                    canonical_rule=case.canonical_rule,
                    level=stored.level if stored else "",
                    rebuilt_files=stored.rebuilt_files if stored else 0,
                    remarks=[remark for remark in remarks if remark],
                    excerpt=self._read_excerpt(case) if self._include_evidence else None,
                )
            )
        return items

    def _read_excerpt(self, case: ClusterCase) -> Excerpt | None:
        moments = session_moments(self._conn, case.session_id)
        mistake = find_mistake(moments, case.candidate_id)
        correction = next((m for m in moments if m.record_id == case.candidate_id), None)
        if mistake is None or correction is None:
            return None
        return Excerpt(
            _shorten(mistake.request.fields.get("text", "")),
            _shorten(correction.fields.get("text", "")) or "The action was stopped or refused.",
        )


def reason_to_skip(rule: Rule) -> str:
    if rule.state is RuleState.REJECTED:
        return "rejected"
    if rule.kind == "skill":
        return "it is a skill"
    # Both arms would contain the rule.
    return f"already present in {rule.present_in}, not followed" if rule.present_in else ""


def pick_check(rule: Rule, attempts: Sequence[CheckAttempt]) -> CheckNumbers | None:
    """The check in use, or the best one that was refused."""
    if not attempts:
        return None
    best = attempts[-1] if rule.check else max(attempts, key=lambda item: item.flagged_cases)
    return CheckNumbers(
        best.flagged_cases, best.cases, best.flagged_others, best.others, rule.check is not None
    )


def _describe_decision(rule: Rule) -> str:
    if not rule.decided_at:
        return ""
    reason = f": {rule.decision_reason}" if rule.decision_reason else ""
    return f"{rule.state.capitalize()} on {rule.decided_at[:10]}{reason}"


def _weakness(rule: RuleReport) -> tuple[bool, int, float, int, int]:
    """Sort key: strongest evidence first, rejected rules last."""
    rank, gap = len(_STRENGTH), 0.0
    if rule.summary:
        rank = _STRENGTH.index(rule.summary.outcome)
        arms = (rule.summary.with_rule, rule.summary.without)
        shares = [arm.passed / arm.runs if arm.runs else 0.0 for arm in arms]
        gap = abs(shares[0] - shares[1])
    return (rule.state == RuleState.REJECTED, rank, -gap, -rule.corrections, rule.number)


def _name(project: str) -> str:
    return PurePath(project).name or project


def _shorten(text: str) -> str:
    text = " ".join(redact_text(text).split())
    return text if len(text) <= _MAX_EXCERPT else f"{text[:_MAX_EXCERPT].rstrip()} (cut)"
