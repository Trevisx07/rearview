"""Small declarative checks on what an agent did. Plain code decides, no model."""

from rearview.checks.evaluate import CheckResult, Status, evaluate
from rearview.checks.spec import Check, CheckError, CheckKind, parse_check, render_check

__all__ = [
    "Check",
    "CheckError",
    "CheckKind",
    "CheckResult",
    "Status",
    "evaluate",
    "parse_check",
    "render_check",
]
