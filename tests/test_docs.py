"""Keeps the published files true to the code."""

import argparse
import json
import re
import shlex
import tomllib
from pathlib import Path

import pytest

from rearview import theme
from rearview.cli import build_parser
from rearview.settings import Settings

ROOT = Path(__file__).parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
BLOCKS = "\n".join(re.findall(r"```\n(.*?)```", README, re.DOTALL))
EXAMPLES = re.findall(r"^(?:uv run )?rearview (.+)$", BLOCKS, re.MULTILINE)
INLINE = re.findall(r"`rearview ([^`]+)`", README)


@pytest.mark.parametrize("line", sorted({*EXAMPLES, *INLINE}))
def test_every_command_in_the_readme_is_understood(line: str) -> None:
    build_parser().parse_args(shlex.split(line))


def test_readme_lists_every_command() -> None:
    [commands] = [
        action.choices
        for action in build_parser()._actions
        if isinstance(action, argparse._SubParsersAction)
    ]
    table = README.split("## Commands", 1)[1].split("## Uninstall", 1)[0]
    listed = {
        name.split()[0]
        for row in re.findall(r"^\| (`.*?) \|", table, re.MULTILINE)
        for name in re.findall(r"`([^`]+)`", row)
    }
    assert listed == set(commands)


def test_readme_shows_the_real_defaults() -> None:
    shown = dict(re.findall(r"^(\w+) = ([\d.]+)$", BLOCKS, re.MULTILINE))
    assert shown
    assert {name: str(getattr(Settings(), name)) for name in shown} == shown


def test_versions_agree() -> None:
    project = tomllib.loads((ROOT / "plugin/pyproject.toml").read_text())["project"]
    manifest = json.loads((ROOT / "plugin/.claude-plugin/plugin.json").read_text())
    version = project["version"]
    assert manifest["version"] == version
    assert f"/{version}/bin/rearview" in README
    assert f"## {version}" in (ROOT / "CHANGELOG.md").read_text()


def test_marketplace_points_at_the_plugin() -> None:
    marketplace = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())
    [plugin] = marketplace["plugins"]
    manifest = json.loads((ROOT / plugin["source"] / ".claude-plugin/plugin.json").read_text())
    assert (plugin["name"], plugin["description"]) == (manifest["name"], manifest["description"])


def test_diagram_uses_the_palette() -> None:
    colours = {value for name, value in vars(theme).items() if name.isupper()}
    diagram = (ROOT / "docs/images/stages.svg").read_text()
    assert set(re.findall(r"#[0-9A-Fa-f]{6}", diagram)) <= colours


@pytest.mark.parametrize("path", sorted(ROOT.glob("*.md")) + sorted(ROOT.glob("docs/*.md")))
def test_links_and_dashes(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    assert not re.search("[\u2013\u2014]", text)
    for target in re.findall(r"\]\((?!https?:)([^)#]+)", text):
        assert (path.parent / target).exists(), target
