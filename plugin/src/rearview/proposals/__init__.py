"""Drafts one rule per cluster, with a check that is proven on the original mistakes."""

from rearview.proposals.instructions import InstructionFile, read_instructions
from rearview.proposals.prompt import PROMPT_VERSION
from rearview.proposals.service import ProposalResult, propose

__all__ = [
    "PROMPT_VERSION",
    "InstructionFile",
    "ProposalResult",
    "propose",
    "read_instructions",
]
