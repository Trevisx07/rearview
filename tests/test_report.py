"""Both renderers against snapshots. REARVIEW_UPDATE_SNAPSHOTS=1 writes them again."""

import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
from dataclasses import replace
from importlib.resources import files
from pathlib import Path

import pytest

from rearview import config, theme
from rearview.cli import main
from rearview.grading import Outcome
from rearview.report import HtmlRenderer, Renderer, TerminalRenderer
from rearview.storage.connection import open_database
from rearview.storage.replays import ReplayRepository, StoredCase
from rearview.storage.rules import CheckAttempt, RuleDraft, RuleRepository
from reports import sample_report
from sessions import add_cluster

SNAPSHOTS = Path(__file__).parent / "snapshots"
CHROME = shutil.which("google-chrome") or shutil.which("chromium")
ESCAPE = re.compile(r"\x1b\[[0-9;]*m")


def without_fonts(page: str) -> str:
    return re.sub(r"base64,[\w+/=]+", "base64,FONT", page)


@pytest.mark.parametrize(
    ("renderer", "name"),
    [
        (TerminalRenderer(use_colour=False), "report.txt"),
        (TerminalRenderer(use_colour=False, width=44), "report-narrow.txt"),
        (HtmlRenderer(), "report.html"),
    ],
)
def test_snapshot(renderer: Renderer, name: str) -> None:
    text = without_fonts(renderer.render(sample_report()))
    path = SNAPSHOTS / name
    if os.environ.get("REARVIEW_UPDATE_SNAPSHOTS") == "1":
        path.write_text(text, encoding="utf-8")
    assert text == path.read_text(encoding="utf-8")


def test_colour_changes_nothing_but_colour() -> None:
    coloured = TerminalRenderer(use_colour=True).render(sample_report())
    assert coloured != ESCAPE.sub("", coloured)
    assert ESCAPE.sub("", coloured) == TerminalRenderer(use_colour=False).render(sample_report())


@pytest.mark.parametrize("renderer", [TerminalRenderer(use_colour=False), HtmlRenderer()])
def test_every_result_names_its_level(renderer: Renderer) -> None:
    text = " ".join(renderer.render(sample_report()).split())
    assert "Improved, at level A" in text
    assert "Got worse, at level B" in text
    assert "at mixed levels A and C" in text
    assert "1 run could not be graded" in text


@pytest.mark.parametrize("renderer", [TerminalRenderer(use_colour=False), HtmlRenderer()])
def test_excerpts_come_with_a_warning(renderer: Renderer) -> None:
    text, private = (renderer.render(sample_report(private=flag)) for flag in (False, True))
    assert "private content" not in text
    assert "No, we use bun here." not in text
    assert "Contains private content" in private
    assert "No, we use bun here." in private


def test_text_is_escaped() -> None:
    page = HtmlRenderer().render(sample_report(private=True))
    assert "&lt;summary&gt;" in page
    assert "<b>" not in page


@pytest.mark.parametrize("renderer", [TerminalRenderer(use_colour=False), HtmlRenderer()])
def test_empty_report_says_what_to_do(renderer: Renderer) -> None:
    assert "rearview propose" in renderer.render(replace(sample_report(), rules=[]))


def test_style_leaves_colours_to_the_theme_and_stays_flat() -> None:
    css = files("rearview.report").joinpath("style.css").read_text(encoding="utf-8")
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", css)
    assert not re.search(r"gradient|shadow|italic|uppercase|url\(|@import", css)


def contrast(first: str, second: str) -> float:
    def luminance(colour: str) -> float:
        parts = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize("ground", [theme.CHARCOAL, theme.SURFACE])
def test_contrast(ground: str) -> None:
    assert all(contrast(c, ground) >= 4.5 for c in (theme.TEXT, theme.GREY, theme.AMBER))
    # Marks and the large outcome only, never small text.
    assert all(contrast(c, ground) >= 3 for c in (theme.GREEN, theme.RED))


def test_page_refers_to_nothing_outside() -> None:
    page = without_fonts(HtmlRenderer().render(sample_report(private=True)))
    assert not re.search(r"https?:|//[a-z]|<script|<link|<img|<iframe| on\w+=| src=| href=", page)
    assert set(re.findall(r"url\((\w+:)", page)) == {"data:"}
    assert "default-src 'none'" in page


@pytest.mark.skipif(CHROME is None, reason="needs Chrome")
def test_browser_makes_no_request(tmp_path: Path) -> None:
    """The second page proves that a request would have been seen."""
    (tmp_path / "report.html").write_text(HtmlRenderer().render(sample_report(private=True)))
    (tmp_path / "control.html").write_text('<img src="http://control.invalid/x.png">')
    assert requested_urls(tmp_path / "report.html") == set()
    assert "http://control.invalid/x.png" in requested_urls(tmp_path / "control.html")


def requested_urls(page: Path) -> set[str]:
    log = page.with_suffix(".log")
    command = [
        *(str(CHROME), "--headless=new", "--disable-gpu", "--no-first-run"),
        *("--disable-background-networking", "--disable-component-update", "--disable-sync"),
        *("--disable-extensions", "--host-resolver-rules=MAP * ~NOTFOUND"),
        f"--user-data-dir={page.with_suffix('.profile')}",
        *(f"--log-net-log={log}", "--virtual-time-budget=2000", "--dump-dom", page.as_uri()),
    ]
    subprocess.run(command, check=True, capture_output=True, timeout=60)
    urls = {
        event["params"]["url"]
        for event in json.loads(log.read_text())["events"]
        if "url" in event.get("params", {})
    }
    # Chrome asks its own servers at startup. The page has no way to name them.
    own = re.compile(
        r"(file|data|chrome[\w-]*|about|devtools):|https?://[\w.-]*(google|googleapis|gstatic)\.com"
    )
    return {url for url in urls if not own.match(url)}


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    monkeypatch.setenv(config.HOME_ENV, str(home))
    monkeypatch.setenv(config.CLAUDE_CONFIG_ENV, str(tmp_path / "claude"))
    with open_database(home / config.DATABASE_NAME, config.CLI_BUSY_TIMEOUT_MS) as conn:
        fill(conn)
    return home


def fill(conn: sqlite3.Connection) -> None:
    cluster = add_cluster(conn, ["npm i"] * 3, requests=["add the secret page"] * 3)
    rules = RuleRepository(conn)
    draft = RuleDraft(cluster, "Use bun.", "user", None, "claude_md", "", "", "")
    rule_id = rules.add(draft, "m", "p")
    refused = CheckAttempt({}, 2, 3, 9, 20, "it also flags 9 of 20 ordinary turns")
    rules.save_checks(rule_id, [refused], "v")
    case = rules.cases(cluster)[0]
    stored = StoredCase(
        case.candidate_id, "", "", "", "", "unknown", "p", "", "B", 3, ["not a git repository"]
    )
    ReplayRepository(conn, "sonnet", "v").save_cases(rule_id, [stored])


def test_report_from_the_database(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    del home
    assert main(["report"]) == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "\x1b" not in text
    assert "1 recurring mistake, 0 rules replayed" in text
    assert Outcome.NOT_ENOUGH_CASES.capitalize() in text
    assert "1 of 3 cases can be replayed: 1 at level B" in text
    assert "caught 2 of 3 past mistakes" in text
    assert "secret page" not in text


def test_html_report_is_a_private_file(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["report", "--html"]) == 0
    path = home / "report.html"
    assert str(path) in capsys.readouterr().out
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    page = path.read_text()
    assert "3 files rebuilt. Not a git repository" in page
    assert "secret page" not in page


def test_excerpts_go_to_a_file_of_their_own(home: Path) -> None:
    main(["report", "--html"])
    main(["report", "--html", "--include-evidence"])
    assert "secret page" in (home / "report-private.html").read_text()
    assert "secret page" not in (home / "report.html").read_text()
