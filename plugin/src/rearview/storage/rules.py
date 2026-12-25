"""Stores proposed rules and the checks written for them."""

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from rearview.clock import now_utc
from rearview.jsontypes import JsonObject
from rearview.storage.connection import transaction


class RuleState(StrEnum):
    PROPOSED = "proposed"
    TESTED = "tested"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class CheckAttempt:
    """How a check did against history. problem is empty if it can be used."""

    spec: JsonObject
    flagged_cases: int = 0
    cases: int = 0
    flagged_others: int = 0
    others: int = 0
    problem: str = ""


@dataclass(frozen=True, slots=True)
class RuleDraft:
    cluster_id: int
    text: str
    scope: str
    project: str | None
    kind: str
    procedure: str
    present_line: str
    present_in: str


@dataclass(frozen=True, slots=True)
class Rule:
    """check is the spec in use, or None if a model grades this rule."""

    rule_id: int
    cluster_id: int
    text: str
    scope: str
    project: str | None
    kind: str
    grading: str
    state: RuleState
    present_line: str
    present_in: str
    note: str
    decided_at: str
    decision_reason: str
    procedure: str
    check: JsonObject | None


@dataclass(frozen=True, slots=True)
class ClusterCase:
    candidate_id: str
    session_id: str
    project: str
    canonical_rule: str
    what_agent_did: str
    what_user_wanted: str
    occurred_at: str


class RuleRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def clusters_without_rule(self, min_size: int) -> Sequence[tuple[int, str]]:
        """Active clusters that need a rule, as id and typical rule."""
        rows = self._conn.execute(
            """
            SELECT cluster_id, medoid_rule FROM clusters JOIN cluster_members USING (cluster_id)
            WHERE is_active = 1 AND cluster_id NOT IN (SELECT cluster_id FROM rules)
            GROUP BY cluster_id HAVING count(*) >= ? ORDER BY cluster_id
            """,
            (min_size,),
        )
        return [(row[0], row[1]) for row in rows]

    def rules_to_recheck(self, check_version: str) -> Sequence[Rule]:
        """Rules without a decision whose check was tried under other conditions."""
        rows = self._conn.execute(
            "SELECT rule_id FROM rules WHERE check_version <> ? AND state IN (?, ?)",
            (check_version, RuleState.PROPOSED, RuleState.TESTED),
        )
        outdated = {row[0] for row in rows}
        return [rule for rule in self.rules() if rule.rule_id in outdated]

    def cases(self, cluster_id: int) -> Sequence[ClusterCase]:
        """The corrections of a cluster: those that state its typical rule first, then the newest.
        Any judge version may have read them."""
        rows = self._conn.execute(
            """
            SELECT candidate_id, session_id, project, canonical_rule,
                   what_agent_did, what_user_wanted, occurred_at
            FROM cluster_members JOIN clusters USING (cluster_id)
            JOIN candidates USING (candidate_id)
            JOIN sessions USING (session_id) JOIN verdicts USING (window_hash)
            WHERE cluster_id = ? AND canonical_rule <> ''
            GROUP BY candidate_id
            ORDER BY canonical_rule = medoid_rule DESC, occurred_at DESC, candidate_id
            """,
            (cluster_id,),
        )
        return [ClusterCase(*row) for row in rows]

    def add(self, draft: RuleDraft, model: str, prompt_version: str) -> int:
        """A model grades the rule until a check is saved for it."""
        row = self._conn.execute(
            """
            INSERT INTO rules (cluster_id, text, scope, project, kind, procedure, grading, state,
                present_line, present_in, model, prompt_version, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'judge', ?, ?, ?, ?, ?, ?) RETURNING rule_id
            """,
            (
                draft.cluster_id,
                draft.text,
                draft.scope,
                draft.project,
                draft.kind,
                draft.procedure,
                RuleState.PROPOSED,
                draft.present_line,
                draft.present_in,
                model,
                prompt_version,
                now_utc(),
            ),
        )
        return int(row.fetchone()[0])

    def save_checks(self, rule_id: int, attempts: Sequence[CheckAttempt], version: str) -> None:
        """Add the attempts of one round. The last one grades the rule if it has no problem."""
        is_usable = bool(attempts) and not attempts[-1].problem
        with transaction(self._conn):
            start = self._conn.execute(
                "SELECT coalesce(max(attempt), 0) + 1 FROM checks WHERE rule_id = ?", (rule_id,)
            ).fetchone()[0]
            self._conn.executemany(
                "INSERT INTO checks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        rule_id,
                        number,
                        json.dumps(attempt.spec),
                        attempt.flagged_cases,
                        attempt.cases,
                        attempt.flagged_others,
                        attempt.others,
                        attempt.problem,
                        version,
                    )
                    for number, attempt in enumerate(attempts, start=start)
                ],
            )
            self._conn.execute(
                "UPDATE rules SET grading = ?, check_version = ? WHERE rule_id = ?",
                ("code" if is_usable else "judge", version, rule_id),
            )

    def rules(self) -> Sequence[Rule]:
        rows = self._conn.execute(
            """
            SELECT rule_id, cluster_id, text, scope, project, kind, grading, state,
                   present_line, present_in, note, decided_at, decision_reason, procedure,
                   (SELECT spec FROM checks
                    WHERE checks.rule_id = rules.rule_id AND problem = ''
                      AND version = check_version AND grading = 'code'
                    ORDER BY attempt DESC LIMIT 1) AS spec
            FROM rules ORDER BY rule_id
            """
        )
        return [
            Rule(
                rule_id=row["rule_id"],
                cluster_id=row["cluster_id"],
                text=row["text"],
                scope=row["scope"],
                project=row["project"],
                kind=row["kind"],
                grading=row["grading"],
                state=RuleState(row["state"]),
                present_line=row["present_line"],
                present_in=row["present_in"],
                note=row["note"],
                decided_at=row["decided_at"],
                decision_reason=row["decision_reason"],
                procedure=row["procedure"],
                check=json.loads(row["spec"]) if row["spec"] else None,
            )
            for row in rows
        ]

    def attempts(self, rule_id: int) -> Sequence[CheckAttempt]:
        """All attempts, oldest first, also those from before the gate changed."""
        rows = self._conn.execute(
            """
            SELECT spec, flagged_cases, cases, flagged_others, others, problem
            FROM checks WHERE rule_id = ? ORDER BY attempt
            """,
            (rule_id,),
        )
        return [CheckAttempt(json.loads(row[0]), *row[1:]) for row in rows]

    def decide(self, rule_id: int, state: RuleState, reason: str) -> None:
        self._conn.execute(
            "UPDATE rules SET state = ?, decided_at = ?, decision_reason = ? WHERE rule_id = ?",
            (state, now_utc(), reason, rule_id),
        )

    def set_note(self, rule_id: int, note: str) -> None:
        self._conn.execute("UPDATE rules SET note = ? WHERE rule_id = ?", (note, rule_id))

    def mark_tested(self, rule_id: int) -> None:
        """Only moves forward. A decision by the user is never undone here."""
        self._conn.execute(
            "UPDATE rules SET state = ? WHERE rule_id = ? AND state = ?",
            (RuleState.TESTED, rule_id, RuleState.PROPOSED),
        )
