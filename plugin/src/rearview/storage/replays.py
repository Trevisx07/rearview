"""Stores replay cases, runs and grades."""

import json
import sqlite3
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass

from rearview.actions import Action, ActionLog, Outcome
from rearview.clock import now_utc
from rearview.payload import build_payload
from rearview.storage.connection import transaction


@dataclass(frozen=True, slots=True)
class StoredCase:
    """Field order matches the table after rule_id."""

    candidate_id: str
    repo: str
    subfolder: str
    commit: str
    branch: str
    precision: str
    prompt: str
    problem: str
    level: str
    rebuilt_files: int
    caveats: Sequence[str]


@dataclass(frozen=True, slots=True)
class StoredRun:
    session_id: str
    candidate_id: str
    arm: str
    level: str
    model: str
    prompt_version: str
    started_at: str
    stop: str
    log: ActionLog
    problem: str


@dataclass(frozen=True, slots=True)
class UngradedRun:
    session_id: str
    prompt: str
    log: ActionLog


@dataclass(frozen=True, slots=True)
class Grade:
    session_id: str
    grade: str
    evidence: str


@dataclass(frozen=True, slots=True)
class GradedRun:
    candidate_id: str
    arm: str
    level: str
    grade: str


@dataclass(frozen=True, slots=True)
class ReplayUsage:
    """Averages over valid runs. tokens includes what was read from the prompt cache."""

    runs: int
    invalid_runs: int
    tokens_per_run: int
    output_tokens_per_run: int
    cost_per_run: float


class ReplayRepository:
    """Results belong to one model and prompt version. Others are kept but not mixed in."""

    def __init__(self, conn: sqlite3.Connection, model: str, prompt_version: str) -> None:
        self._conn = conn
        self.model = model
        self._version = (model, prompt_version)

    def possible_corrections(self, session_id: str) -> frozenset[str]:
        rows = self._conn.execute(
            "SELECT candidate_id FROM candidates WHERE session_id = ?", (session_id,)
        )
        return frozenset(row[0] for row in rows)

    def save_cases(self, rule_id: int, cases: Sequence[StoredCase]) -> None:
        with transaction(self._conn):
            for case in cases:
                values = asdict(case)
                values["caveats"] = "\n".join(case.caveats)
                values["prompt"] = build_payload({"prompt": case.prompt}).fields["prompt"]
                self._conn.execute(
                    """
                    INSERT INTO replay_cases VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT DO UPDATE SET
                        repo = excluded.repo, subfolder = excluded.subfolder,
                        commit_sha = excluded.commit_sha, branch = excluded.branch,
                        precision = excluded.precision, prompt = excluded.prompt,
                        problem = excluded.problem, level = excluded.level,
                        rebuilt_files = excluded.rebuilt_files, caveats = excluded.caveats
                    """,
                    (rule_id, *values.values()),
                )

    def stored_cases(self, rule_id: int) -> Mapping[str, StoredCase]:
        rows = self._conn.execute(
            """
            SELECT candidate_id, repo, subfolder, commit_sha, branch, precision, prompt, problem,
                   level, rebuilt_files, caveats
            FROM replay_cases WHERE rule_id = ?
            """,
            (rule_id,),
        )
        return {
            row["candidate_id"]: StoredCase(
                candidate_id=row["candidate_id"],
                repo=row["repo"],
                subfolder=row["subfolder"],
                commit=row["commit_sha"],
                branch=row["branch"],
                precision=row["precision"],
                prompt=row["prompt"],
                problem=row["problem"],
                level=row["level"],
                rebuilt_files=row["rebuilt_files"],
                caveats=row["caveats"].splitlines(),
            )
            for row in rows
        }

    def problems(self, rule_id: int) -> Counter[str]:
        """How many cases have each problem. An empty problem means replayable."""
        rows = self._conn.execute(
            "SELECT problem, count(*) FROM replay_cases WHERE rule_id = ? GROUP BY problem",
            (rule_id,),
        )
        return Counter(dict(rows.fetchall()))

    def levels(self, rule_id: int) -> Counter[str]:
        """How many cases can be replayed at each level."""
        rows = self._conn.execute(
            "SELECT level, count(*) FROM replay_cases WHERE rule_id = ? AND problem = ''"
            " GROUP BY level",
            (rule_id,),
        )
        return Counter(dict(rows.fetchall()))

    def valid_runs(self, rule_id: int) -> Counter[tuple[str, str, str]]:
        """How many usable runs exist per case, arm and level."""
        rows = self._conn.execute(
            """
            SELECT candidate_id, arm, level, count(*) FROM replay_runs
            WHERE rule_id = ? AND model = ? AND prompt_version = ? AND problem = ''
            GROUP BY candidate_id, arm, level
            """,
            (rule_id, *self._version),
        )
        return Counter({(row[0], row[1], row[2]): row[3] for row in rows})

    def save_run(self, rule_id: int, run: StoredRun) -> None:
        answer = build_payload({"answer": run.log.final_text}).fields["answer"]
        self._conn.execute(
            "INSERT INTO replay_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run.session_id,
                rule_id,
                run.candidate_id,
                run.arm,
                run.model,
                run.prompt_version,
                run.started_at,
                run.stop,
                json.dumps([_store_action(action) for action in run.log.actions]),
                answer,
                run.problem,
                run.level,
            ),
        )

    def ungraded(self, rule_id: int, graded_by: str) -> Sequence[UngradedRun]:
        """Valid runs without a grade from this grader, in an order that hides the arm."""
        rows = self._conn.execute(
            """
            SELECT session_id, prompt, actions, stop, answer
            FROM replay_runs JOIN replay_cases USING (rule_id, candidate_id)
            WHERE rule_id = ? AND model = ? AND prompt_version = ? AND replay_runs.problem = ''
              AND session_id NOT IN (SELECT session_id FROM grades WHERE graded_by = ?)
            ORDER BY session_id
            """,
            (rule_id, *self._version, graded_by),
        )
        return [
            UngradedRun(row[0], row[1], _load_log(row[2], row[3] == "finished", row[4]))
            for row in rows
        ]

    def save_grades(self, grades: Sequence[Grade], graded_by: str) -> None:
        graded_at = now_utc()
        with transaction(self._conn):
            self._conn.executemany(
                "INSERT OR REPLACE INTO grades VALUES (?, ?, ?, ?, ?)",
                [
                    (item.session_id, item.grade, item.evidence, graded_by, graded_at)
                    for item in grades
                ],
            )

    def graded_runs(self, rule_id: int) -> Sequence[GradedRun]:
        rows = self._conn.execute(
            """
            SELECT candidate_id, arm, level, grade FROM replay_runs JOIN grades USING (session_id)
            WHERE rule_id = ? AND model = ? AND prompt_version = ? AND problem = ''
            ORDER BY started_at
            """,
            (rule_id, *self._version),
        )
        return [GradedRun(*row) for row in rows]

    def file_needs(self, model: str, prompt_version: str) -> Mapping[str, bool]:
        rows = self._conn.execute(
            """
            SELECT candidate_id, needs_files FROM file_needs
            WHERE model = ? AND prompt_version = ?
            """,
            (model, prompt_version),
        )
        return {row[0]: bool(row[1]) for row in rows}

    def save_file_needs(
        self, needs: Mapping[str, tuple[bool, str]], model: str, prompt_version: str
    ) -> None:
        with transaction(self._conn):
            self._conn.executemany(
                "INSERT OR REPLACE INTO file_needs VALUES (?, ?, ?, ?, ?)",
                [
                    (candidate_id, model, prompt_version, int(needed), reason)
                    for candidate_id, (needed, reason) in needs.items()
                ],
            )

    def usage(self) -> ReplayUsage:
        row = self._conn.execute(
            """
            SELECT count(*) FILTER (WHERE problem = ''), count(*) FILTER (WHERE problem <> ''),
                   avg(input_tokens + cache_creation_tokens + cache_read_tokens + output_tokens)
                       FILTER (WHERE problem = ''),
                   avg(output_tokens) FILTER (WHERE problem = ''),
                   avg(cost_usd) FILTER (WHERE problem = '')
            FROM replay_runs JOIN llm_calls USING (session_id)
            WHERE replay_runs.model = ? AND replay_runs.prompt_version = ?
            """,
            self._version,
        ).fetchone()
        return ReplayUsage(row[0], row[1], round(row[2] or 0), round(row[3] or 0), row[4] or 0.0)


def _store_action(action: Action) -> Mapping[str, str]:
    fields = build_payload(
        {"command": action.command, "path": action.path, "content": action.content}
    ).fields
    return {"tool": action.tool, "outcome": action.outcome.value, **fields}


def _load_log(actions: str, finished: bool, answer: str) -> ActionLog:
    return ActionLog(
        actions=tuple(
            Action(
                item["tool"],
                item["command"],
                item["path"],
                Outcome(item["outcome"]),
                item.get("content", ""),
            )
            for item in json.loads(actions)
        ),
        finished=finished,
        final_text=answer,
    )
