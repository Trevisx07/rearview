"""The report: one data model, built once, and a renderer for each surface."""

from rearview.report.build import ReportBuilder, reason_to_skip
from rearview.report.html import HtmlRenderer
from rearview.report.model import Report, RuleReport
from rearview.report.terminal import Renderer, TerminalRenderer

__all__ = [
    "HtmlRenderer",
    "Renderer",
    "Report",
    "ReportBuilder",
    "RuleReport",
    "TerminalRenderer",
    "reason_to_skip",
]
