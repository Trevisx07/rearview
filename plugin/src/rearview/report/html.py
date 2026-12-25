"""The report as one HTML file that loads nothing: no script, no link, no remote font."""

from base64 import b64encode
from collections.abc import Iterator
from html import escape
from importlib.resources import files

from rearview import theme
from rearview.config import PRODUCT_NAME
from rearview.grading import ArmCount, LevelCount, Outcome
from rearview.report import wording
from rearview.report.model import Evidence, Report, RuleReport
from rearview.text import plural

# The browser enforces the promise as well, should a mistake ever slip in here.
_POLICY = "default-src 'none'; style-src 'unsafe-inline'; font-src data:"
_COLOURS = {
    "ground": theme.CHARCOAL,
    "surface": theme.SURFACE,
    "line": theme.LINE,
    "text": theme.TEXT,
    "quiet": theme.GREY,
    "accent": theme.AMBER,
    "good": theme.GREEN,
    "bad": theme.RED,
}
_FONTS = (
    ("IBM Plex Sans", 400, "ibm-plex-sans-latin-400-normal.woff2"),
    ("IBM Plex Sans", 600, "ibm-plex-sans-latin-600-normal.woff2"),
    ("IBM Plex Mono", 400, "ibm-plex-mono-latin-400-normal.woff2"),
    ("IBM Plex Mono", 500, "ibm-plex-mono-latin-500-normal.woff2"),
)
# A rear-view mirror on its stem, with one light in it.
_MARK = f"""<svg width="40" height="28" viewBox="0 0 40 28" fill="none" aria-hidden="true">
<path d="M20 1v6M6 7h28a4 4 0 0 1 4 5l-2 9a5 5 0 0 1-5 4H9a5 5 0 0 1-5-4l-2-9a4 4 0 0 1 4-5z" \
stroke="{theme.TEXT}" stroke-width="2"/>
<rect x="25" y="13" width="6" height="6" fill="{theme.AMBER}"/></svg>"""


class HtmlRenderer:
    def render(self, report: Report) -> str:
        return "\n".join(_page(report)) + "\n"


def _page(report: Report) -> Iterator[str]:
    yield "<!DOCTYPE html>"
    yield '<html lang="en">'
    yield "<head>"
    yield '<meta charset="utf-8">'
    yield f'<meta http-equiv="Content-Security-Policy" content="{_POLICY}">'
    yield '<meta name="viewport" content="width=device-width, initial-scale=1">'
    kind = f"{wording.SYNTHETIC}, " if report.is_synthetic else ""
    yield f"<title>{kind}{PRODUCT_NAME} report</title>"
    yield f"<style>\n{_style()}</style>"
    yield "</head>"
    yield "<body>"
    yield f'<header><h1 class="wordmark mono">{_MARK}{PRODUCT_NAME}</h1>'
    yield f'<time class="quiet small">{escape(report.created_on)}</time></header>'
    if report.is_synthetic:
        yield f'<p class="notice" role="note">{escape(wording.SYNTHETIC_NOTICE)}</p>'
    if report.has_private_content:
        yield f'<p class="warning" role="note">{escape(wording.PRIVATE)}</p>'
    yield '<dl class="headline">'
    for count, label in wording.headline(report):
        yield (f'<div><dt class="quiet small">{label}</dt><dd class="number">{count:,}</dd></div>')
    yield "</dl>"
    yield "<main>"
    if report.rules:
        yield '<p class="legend quiet small">'
        yield f"<span>{_cells(1, '', 0)}a run that avoided the mistake</span>"
        yield f"<span>{_cells(0, '', 1)}a run that repeated it</span></p>"
    else:
        yield f"<p>{escape(wording.NO_RULES)}</p>"
    for rule in report.rules:
        yield from _rule(rule)
    yield "</main>"
    yield '<section class="methods"><h2>How this was measured</h2>'
    for paragraph in wording.describe_methods(report.methods):
        yield f'<p class="quiet small">{escape(paragraph)}</p>'
    yield "</section>"
    yield "</body>"
    yield "</html>"


def _rule(rule: RuleReport) -> Iterator[str]:
    summary = rule.summary
    tone = ""
    if summary and summary.levels:
        tone = {Outcome.IMPROVED: "good", Outcome.GOT_WORSE: "bad"}.get(summary.outcome, "")
    yield f'<article class="rule" id="rule-{rule.number}">'
    yield (
        f'<div class="title"><span class="number">{rule.number}</span>'
        f"<h2>{escape(rule.text)}</h2></div>"
    )
    yield f'<div class="body"><p class="quiet small">{escape(wording.describe_scope(rule))}</p>'
    for level in summary.levels if summary else ():
        yield from _level(level, "good" if tone == "good" else "")
    yield f'<p class="result {tone}">{escape(wording.describe_result(rule))}</p>'
    if summary and summary.undecided:
        yield f'<p class="quiet small">{escape(wording.describe_undecided(summary))}</p>'
    if not summary or not summary.levels:
        yield f'<p class="quiet small">{escape(wording.describe_cases(rule.evidence))}</p>'
    yield f'<p class="quiet small">{escape(wording.describe_grading(rule.check))}</p>'
    if rule.note:
        yield f'<p class="note small">{escape(rule.note)}</p>'
    if rule.decision:
        yield f'<p class="note small">{escape(rule.decision)}</p>'
    steps = " or ".join(f"<code>{escape(step)}</code>" for step in wording.next_step(rule))
    if steps:
        yield f'<p class="decide quiet small">Decide with {steps}</p>'
    if rule.evidence:
        yield "<details>"
        yield f"<summary>Evidence, {plural(len(rule.evidence), 'correction')}</summary>"
        yield '<ul class="evidence">'
        for item in rule.evidence:
            yield from _evidence(item)
        yield "</ul></details>"
    yield "</div></article>"


def _level(level: LevelCount, tone: str) -> Iterator[str]:
    yield f'<div class="level"><p class="small">{escape(wording.describe_level(level))}</p>'
    yield _arm(wording.WITH, level.with_rule, tone)
    yield _arm(wording.WITHOUT, level.without, "")
    yield "</div>"


def _arm(label: str, arm: ArmCount, tone: str) -> str:
    return (
        f'<div class="arm"><span class="small">{label.capitalize()}</span>'
        f"{_cells(arm.passed, tone, arm.runs - arm.passed)}"
        f'<span class="count small">{wording.describe_arm(arm)}</span></div>'
    )


def _cells(passed: int, tone: str, repeated: int) -> str:
    """One cell per run. The count beside the bar says the same, so screen readers skip it."""
    good = f'<i class="{tone}" title="avoided the mistake"></i>' * passed
    bad = '<i class="bad" title="repeated the mistake"></i>' * repeated
    return f'<span class="bar" aria-hidden="true">{good}{bad}</span>'


def _evidence(item: Evidence) -> Iterator[str]:
    yield f'<li><time class="small quiet">{escape(item.date)}</time><div>'
    yield f"<p>{escape(item.canonical_rule)}</p>"
    yield (
        f'<p class="small quiet"><span class="mono">{escape(item.project)}</span>. '
        f"{escape(wording.describe_case(item))}.</p>"
    )
    if item.excerpt:
        yield f'<blockquote class="small">Request: {escape(item.excerpt.request)}</blockquote>'
        yield (
            f'<blockquote class="small">Correction: {escape(item.excerpt.correction)}</blockquote>'
        )
    yield "</div></li>"


def _style() -> str:
    folder = files(__package__)
    faces = "".join(
        f'@font-face {{ font-family: "{family}"; font-weight: {weight}; src: url(data:font/woff2;'
        f"base64,{b64encode((folder / 'fonts' / name).read_bytes()).decode()}) }}\n"
        for family, weight, name in _FONTS
    )
    colours = " ".join(f"--{name}: {value};" for name, value in _COLOURS.items())
    css = (folder / "style.css").read_text(encoding="utf-8")
    return f"{faces}:root {{ {colours} color-scheme: dark; }}\n{css}"
