import ast
import json
from pathlib import Path

import pytest

from rearview import config

PLUGIN_DIR = Path(__file__).parents[1] / "plugin"


def make_checkout(tmp_path: Path) -> Path:
    plugin_root = tmp_path / "repo" / "plugin"
    plugin_root.mkdir(parents=True)
    (tmp_path / "repo" / ".git").mkdir()
    return plugin_root


def test_explicit_home_wins_over_everything(tmp_path: Path) -> None:
    env = {config.HOME_ENV: str(tmp_path / "home"), config.PLUGIN_DATA_ENV: str(tmp_path / "data")}
    assert config.resolve_home(env, make_checkout(tmp_path)) == tmp_path / "home"


def test_development_checkout_wins_over_plugin_data(tmp_path: Path) -> None:
    env = {config.PLUGIN_DATA_ENV: str(tmp_path / "data")}
    plugin_root = make_checkout(tmp_path)
    assert config.resolve_home(env, plugin_root) == tmp_path / "repo" / config.DEV_DIR_NAME


def test_installed_plugin_uses_plugin_data(tmp_path: Path) -> None:
    env = {config.PLUGIN_DATA_ENV: str(tmp_path / "data")}
    assert config.resolve_home(env, tmp_path / "cache" / "0.1.0") == tmp_path / "data"


def test_marketplace_clone_is_not_mistaken_for_a_development_checkout(tmp_path: Path) -> None:
    claude_dir = tmp_path / "claude"
    plugin_root = claude_dir / "plugins" / "marketplaces" / "repo" / "plugin"
    plugin_root.mkdir(parents=True)
    (plugin_root.parent / ".git").mkdir()
    env = {
        config.CLAUDE_CONFIG_ENV: str(claude_dir),
        config.PLUGIN_DATA_ENV: str(tmp_path / "data"),
    }
    assert config.resolve_home(env, plugin_root) == tmp_path / "data"


def test_unresolvable_home_names_the_variable_to_set(tmp_path: Path) -> None:
    with pytest.raises(config.ConfigError, match=config.HOME_ENV):
        config.resolve_home({}, tmp_path / "somewhere")


def test_manifest_name_and_version_match_the_package() -> None:
    manifest = json.loads((PLUGIN_DIR / ".claude-plugin" / "plugin.json").read_text())
    assert manifest["name"] == config.PRODUCT_NAME


def test_product_name_is_only_spelled_out_in_config() -> None:
    offenders = []
    for path in sorted((PLUGIN_DIR / "src").rglob("*.py")):
        if path.name == "config.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and config.PRODUCT_NAME in node.value.lower()
            ):
                offenders.append(f"{path.name}:{node.lineno}")
    assert offenders == []


def test_replays_stay_out_of_claude_folders(tmp_path: Path) -> None:
    """Claude Code refuses to edit files below any .claude folder."""
    plain = tmp_path / "data"
    assert config.replays_dir(plain, {}) == plain / "replays"
    installed = tmp_path / ".claude" / "plugins" / "data" / "x"
    assert config.replays_dir(installed, {"XDG_CACHE_HOME": str(tmp_path / "c")}) == (
        tmp_path / "c" / config.PRODUCT_NAME / "replays"
    )
    assert ".claude" not in config.replays_dir(installed, {}).parts


def test_installed_plugin_finds_its_own_data(tmp_path: Path) -> None:
    env = {config.CLAUDE_CONFIG_ENV: str(tmp_path)}
    root = tmp_path / "plugins" / "cache" / "my.market" / "rearview" / "0.1.0"
    assert config.resolve_home(env, root) == tmp_path / "plugins/data/rearview-my-market"
