"""Repeats past situations with and without a rule, in copies that are thrown away."""

from rearview.replay.agent import ClaudeAgent, RunLimits
from rearview.replay.cases import PROMPT_VERSION, ReplayCase
from rearview.replay.experiment import Experiment, Trial, plan
from rearview.replay.sandbox import DisposableSandbox
from rearview.replay.selection import CaseSelector
from rearview.replay.types import Level, SandboxError

__all__ = [
    "PROMPT_VERSION",
    "CaseSelector",
    "ClaudeAgent",
    "DisposableSandbox",
    "Experiment",
    "Level",
    "ReplayCase",
    "RunLimits",
    "SandboxError",
    "Trial",
    "plan",
]
