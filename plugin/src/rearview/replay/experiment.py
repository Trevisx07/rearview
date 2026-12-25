"""Runs each case with and without the rule and stores what the agent did."""

from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from functools import partial
from threading import Event

from rearview.actions import ActionLog
from rearview.checks import Check, Status, evaluate
from rearview.clock import now_utc
from rearview.llm import ErrorKind, LlmError
from rearview.replay.agent import find_invalidity
from rearview.replay.cases import PROMPT_VERSION, ReplayCase
from rearview.replay.types import Agent, AgentRun, Arm, Sandbox
from rearview.storage.llm_calls import LlmCall, LlmCallRepository
from rearview.storage.replays import ReplayRepository, StoredRun


@dataclass(frozen=True, slots=True)
class Trial:
    case: ReplayCase
    arm: Arm


@dataclass(frozen=True, slots=True)
class _Result:
    trial: Trial
    started_at: str
    run: AgentRun
    problem: str


def plan(
    rule_id: int, cases: Sequence[ReplayCase], runs: int, store: ReplayRepository
) -> list[Trial]:
    """The runs still missing. Arms alternate, so that a change over time affects both alike."""
    done = store.valid_runs(rule_id)
    trials = []
    for number in range(runs):
        for position, case in enumerate(cases):
            arms = list(Arm) if (number + position) % 2 == 0 else list(reversed(Arm))
            trials += [
                Trial(case, arm)
                for arm in arms
                if done[case.candidate_id, arm.value, _level(case)] <= number
            ]
    return trials


class Experiment:
    def __init__(
        self,
        store: ReplayRepository,
        calls: LlmCallRepository,
        sandbox: Sandbox,
        agent: Agent,
        parallel: int,
    ) -> None:
        self._store = store
        self._calls = calls
        self._sandbox = sandbox
        self._agent = agent
        self._parallel = parallel

    def run(
        self, rule_id: int, rule: str, check: Check | None, trials: Sequence[Trial]
    ) -> Iterator[tuple[Trial, str]]:
        """Yield each trial with its problem once it is stored.

        Raises LlmError after storing what is finished if going on is pointless, for example
        at the usage limit. A passing failure only makes its own run invalid.
        """
        is_decided = partial(_is_decided, check)
        stopped = Event()
        fatal: LlmError | None = None
        with ThreadPoolExecutor(self._parallel) as pool:
            futures = [pool.submit(self._try, trial, rule, is_decided, stopped) for trial in trials]
            try:
                for future in as_completed(futures):
                    result = future.result()
                    if result is None:
                        continue
                    self._save(rule_id, result)
                    fatal = fatal or _fatal_error(result.run)
                    yield result.trial, result.problem
            finally:
                stopped.set()
        if fatal:
            raise fatal

    def _try(
        self,
        trial: Trial,
        rule: str,
        is_decided: Callable[[ActionLog], bool],
        stopped: Event,
    ) -> _Result | None:
        """Runs in a worker thread, so it does not touch the database."""
        if stopped.is_set():
            return None
        assert trial.case.source is not None
        started_at = now_utc()
        text = rule if trial.arm is Arm.WITH else None
        with self._sandbox.open(trial.case.source, text) as workspace:
            run = self._agent.run(workspace, trial.case.prompt, is_decided)
            if _fatal_error(run):
                # Set here, because this worker takes the next trial before anyone else can react.
                stopped.set()
            return _Result(trial, started_at, run, find_invalidity(run, workspace))

    def _save(self, rule_id: int, result: _Result) -> None:
        run = result.run
        self._calls.record(
            LlmCall(
                session_id=run.session_id,
                started_at=result.started_at,
                purpose="replay",
                model=run.model,
                prompt_version=PROMPT_VERSION,
                items=1,
                input_tokens=run.usage.input_tokens,
                cache_creation_tokens=run.usage.cache_creation_tokens,
                cache_read_tokens=run.usage.cache_read_tokens,
                output_tokens=run.usage.output_tokens,
                cost_usd=run.usage.cost_usd,
                duration_ms=run.duration_ms,
                error=str(run.error) if run.error else None,
            )
        )
        self._store.save_run(
            rule_id,
            StoredRun(
                session_id=run.session_id,
                candidate_id=result.trial.case.candidate_id,
                arm=result.trial.arm.value,
                level=_level(result.trial.case),
                model=self._store.model,
                prompt_version=PROMPT_VERSION,
                started_at=result.started_at,
                stop=run.stop.value,
                log=run.log,
                problem=result.problem,
            ),
        )


def _level(case: ReplayCase) -> str:
    return case.level.value if case.level else ""


def _is_decided(check: Check | None, log: ActionLog) -> bool:
    return check is not None and evaluate(check, log).status is not Status.OPEN


def _fatal_error(run: AgentRun) -> LlmError | None:
    return run.error if run.error and run.error.kind is not ErrorKind.TRANSIENT else None
