"""Adds a budget, one retry and a log to a transport."""

from rearview.clock import now_utc
from rearview.jsontypes import JsonObject
from rearview.llm.types import (
    BudgetExhaustedError,
    CallOutcome,
    ErrorKind,
    LlmError,
    LlmRequest,
    Transport,
)
from rearview.storage.llm_calls import LlmCall, LlmCallRepository


class LlmClient:
    def __init__(self, transport: Transport, log: LlmCallRepository, max_calls: int) -> None:
        self._transport = transport
        self._log = log
        self._calls_left = max_calls

    def complete(self, request: LlmRequest) -> JsonObject:
        outcome = self._attempt(request)
        if outcome.error and outcome.error.kind is ErrorKind.TRANSIENT:
            outcome = self._attempt(request)
        if outcome.output is not None:
            return outcome.output
        raise outcome.error or LlmError(ErrorKind.TRANSIENT, "empty answer")

    def _attempt(self, request: LlmRequest) -> CallOutcome:
        if self._calls_left <= 0:
            raise BudgetExhaustedError("The call budget for this run is used up")
        self._calls_left -= 1
        started_at = now_utc()
        outcome = self._transport.send(request)
        self._log.record(
            LlmCall(
                session_id=outcome.session_id,
                started_at=started_at,
                purpose=request.purpose,
                model=outcome.model,
                prompt_version=request.prompt_version,
                items=request.items,
                input_tokens=outcome.usage.input_tokens,
                cache_creation_tokens=outcome.usage.cache_creation_tokens,
                cache_read_tokens=outcome.usage.cache_read_tokens,
                output_tokens=outcome.usage.output_tokens,
                cost_usd=outcome.usage.cost_usd,
                duration_ms=outcome.duration_ms,
                error=str(outcome.error) if outcome.error else None,
            )
        )
        return outcome
