"""Repeats past situations with and without a rule, in copies that are thrown away."""

from rearview.replay.agent import ClaudeAgent, RunLimits
from rearview.replay.cases import PROMPT_VERSION, ReplayCase
from rearview.replay.experiment import Experiment, Trial, plan
from rearview.replay.sandbox import GitSandbox
from rearview.replay.selection import select_cases
from rearview.replay.types import SandboxError

__all__ = [
    "PROMPT_VERSION",
    "ClaudeAgent",
    "Experiment",
    "GitSandbox",
    "ReplayCase",
    "RunLimits",
    "SandboxError",
    "Trial",
    "plan",
    "select_cases",
]
