"""Judges pending candidates in batches and saves after each one."""

from collections.abc import Sequence
from dataclasses import dataclass

from rearview.jsontypes import JsonObject, JsonValue, get_str
from rearview.judge.prompt import CATEGORIES, SYSTEM_PROMPT, VERDICT_SCHEMA, render_cases
from rearview.llm import (
    BudgetExhaustedError,
    Completer,
    ErrorKind,
    LlmError,
    LlmRequest,
    RateLimitedError,
)
from rearview.storage.verdicts import Verdict, VerdictRepository


@dataclass(slots=True)
class JudgeResult:
    """stopped says why the run ended early and is empty if it did not."""

    judged: int = 0
    batches: int = 0
    unanswered: int = 0
    failed_batches: int = 0
    stopped: str = ""


def judge(
    verdicts: VerdictRepository, llm: Completer, batch_size: int, limit: int | None = None
) -> JudgeResult:
    result = JudgeResult()
    pending = verdicts.pending()[:limit]
    for start in range(0, len(pending), batch_size):
        batch = pending[start : start + batch_size]
        request = LlmRequest(
            purpose="judge",
            model=verdicts.model,
            prompt_version=verdicts.prompt_version,
            items=len(batch),
            system_prompt=SYSTEM_PROMPT,
            prompt=render_cases([item.window for item in batch]),
            schema=VERDICT_SCHEMA,
        )
        try:
            answer = llm.complete(request)
        except (RateLimitedError, BudgetExhaustedError) as stop:
            result.stopped = str(stop)
            break
        except LlmError as error:
            if error.kind is ErrorKind.PERMANENT:
                result.stopped = str(error)
                break
            result.failed_batches += 1
            continue
        result.batches += 1
        found = read_verdicts(answer, [item.window_hash for item in batch])
        verdicts.save(found)
        result.judged += len(found)
        result.unanswered += len(batch) - len(found)
    return result


def read_verdicts(answer: JsonObject, window_hashes: Sequence[str]) -> list[Verdict]:
    """Keep valid answers only. Cases without one stay pending and are asked again."""
    items = answer.get("verdicts")
    found: dict[str, Verdict] = {}
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        number = item.get("case")
        if isinstance(number, int) and 1 <= number <= len(window_hashes):
            verdict = _read_verdict(item, window_hashes[number - 1])
            if verdict:
                found[verdict.window_hash] = verdict
    return list(found.values())


def _read_verdict(item: dict[str, JsonValue], window_hash: str) -> Verdict | None:
    is_correction, generalizable = item.get("is_correction"), item.get("generalizable")
    confidence, category = item.get("confidence"), item.get("category")
    rule = item.get("canonical_rule")
    if (
        not isinstance(is_correction, bool)
        or not isinstance(generalizable, bool)
        or not isinstance(confidence, int | float)
        or not 0 <= confidence <= 1
        or not isinstance(category, str)
        or category not in CATEGORIES
        or not isinstance(rule, str)
    ):
        return None
    keeps_rule = is_correction and generalizable
    return Verdict(
        window_hash=window_hash,
        is_correction=is_correction,
        confidence=float(confidence),
        category=category,
        what_agent_did=get_str(item, "what_agent_did") or "",
        what_user_wanted=get_str(item, "what_user_wanted") or "",
        generalizable=keeps_rule,
        canonical_rule=rule.strip().rstrip(".") if keeps_rule else "",
    )
