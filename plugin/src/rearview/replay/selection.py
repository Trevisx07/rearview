"""Finds the best level for every case of a rule and stores it, or why there is none."""

import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path

from rearview.checks import parse_check
from rearview.git_state import GitPrecision
from rearview.history import find_mistake
from rearview.llm import Completer
from rearview.replay import needs
from rearview.replay.cases import Evidence, Problem, ReplayCase, assess
from rearview.replay.rebuild import rebuild_files
from rearview.replay.types import GitSource
from rearview.storage.git_snapshots import GitSnapshotRepository
from rearview.storage.moments import session_moments
from rearview.storage.replays import ReplayRepository, StoredCase
from rearview.storage.rules import ClusterCase, Rule, RuleRepository


@dataclass(frozen=True, slots=True)
class CaseSelector:
    """transcripts is Claude Code's folder of projects. It is only read."""

    conn: sqlite3.Connection
    store: ReplayRepository
    transcripts: Path
    model: str

    def select(self, rule: Rule, llm: Completer | None) -> Sequence[ReplayCase]:
        """Usable cases, most faithful first: best level, exact commit, fewest caveats. Equal
        cases stay in their order, which puts the most typical first.

        Without a model, cases that need its decision are stored as undecided.
        """
        check = parse_check(rule.check) if rule.check else None
        known = self.store.file_needs(self.model, needs.PROMPT_VERSION)
        items = RuleRepository(self.conn).cases(rule.cluster_id)
        evidence = [self._gather(item, known) for item in items]
        cases = [assess(item, facts, check) for item, facts in zip(items, evidence, strict=True)]
        undecided = [
            needs.OpenCase(case.candidate_id, case.prompt, item.what_agent_did)
            for item, case in zip(items, cases, strict=True)
            if case.problem is Problem.UNDECIDED
        ]
        if undecided and llm:
            decided = needs.ask_file_needs(undecided, llm, self.model)
            self.store.save_file_needs(decided, self.model, needs.PROMPT_VERSION)
            for number, item in enumerate(items):
                if item.candidate_id in decided:
                    needed = decided[item.candidate_id][0]
                    facts = replace(evidence[number], needs_files=needed)
                    cases[number] = assess(item, facts, check)
        self.store.save_cases(rule.rule_id, [_to_stored(case) for case in cases])
        usable = [case for case in cases if case.level]
        return sorted(
            usable,
            key=lambda case: (
                case.level or "",
                case.precision is not GitPrecision.EXACT,
                len(case.caveats),
            ),
        )

    def _gather(self, item: ClusterCase, known: Mapping[str, bool]) -> Evidence:
        moments = session_moments(self.conn, item.session_id)
        mistake = find_mistake(moments, item.candidate_id)
        asked_at = mistake.request.occurred_at if mistake else ""
        corrected_at = next(m.occurred_at for m in moments if m.record_id == item.candidate_id)
        paths = self.transcripts.glob(f"*/{item.session_id}.jsonl")
        transcript = next(paths, self.transcripts / "missing")
        return Evidence(
            moments=moments,
            state=GitSnapshotRepository(self.conn).state_at(item.session_id, asked_at)
            if asked_at
            else None,
            possible_corrections=self.store.possible_corrections(item.session_id),
            rebuild=partial(rebuild_files, transcript, item.project, asked_at, corrected_at),
            needs_files=known.get(item.candidate_id),
        )


def _to_stored(case: ReplayCase) -> StoredCase:
    source = case.source if isinstance(case.source, GitSource) else None
    return StoredCase(
        candidate_id=case.candidate_id,
        repo=str(source.repo) if source else "",
        subfolder=source.subfolder if source else "",
        commit=source.commit if source else "",
        branch=source.branch if source else "",
        precision=case.precision.value,
        prompt=case.prompt,
        problem=case.problem.value if case.problem else "",
        level=case.level.value if case.level else "",
        rebuilt_files=case.rebuilt_files,
        caveats=case.caveats,
    )
