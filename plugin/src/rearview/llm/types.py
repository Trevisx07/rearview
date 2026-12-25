"""What goes into a model call and what comes out."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from rearview.jsontypes import JsonObject


class ErrorKind(StrEnum):
    TRANSIENT = "transient"  # worth one more try
    PERMANENT = "permanent"  # the same call would fail again
    RATE_LIMIT = "rate_limit"  # stop now, resume later


class LlmError(Exception):
    def __init__(self, kind: ErrorKind, reason: str) -> None:
        super().__init__(f"{kind}: {reason}")
        self.kind = kind


class RateLimitedError(LlmError):
    """The subscription limit is reached. Finished work is kept."""

    def __init__(self) -> None:
        super().__init__(ErrorKind.RATE_LIMIT, "limit reached")


class BudgetExhaustedError(Exception):
    """This run has used all the calls it was allowed."""


@dataclass(frozen=True, slots=True)
class LlmRequest:
    """system_prompt replaces the default one, None keeps it. items is for cost accounting."""

    purpose: str
    model: str
    prompt_version: str
    items: int
    system_prompt: str | None
    prompt: str
    schema: JsonObject


@dataclass(frozen=True, slots=True)
class Usage:
    input_tokens: int = 0
    cache_creation_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0  # an estimate made by the client


@dataclass(frozen=True, slots=True)
class CallOutcome:
    """One attempt. Exactly one of output and error is set."""

    session_id: str
    model: str
    usage: Usage
    duration_ms: int
    output: JsonObject | None = None
    error: LlmError | None = None


class Transport(Protocol):
    """Makes one attempt and reports failure in the outcome instead of raising."""

    def send(self, request: LlmRequest) -> CallOutcome: ...


class Completer(Protocol):
    """What features depend on. Raises LlmError or BudgetExhaustedError."""

    def complete(self, request: LlmRequest) -> JsonObject: ...
