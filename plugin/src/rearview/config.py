"""Single source of truth for the product name, file locations and limits."""

from collections.abc import Mapping
from pathlib import Path

PRODUCT_NAME = "rearview"

HOME_ENV = f"{PRODUCT_NAME.upper()}_HOME"
INTERNAL_ENV = f"{PRODUCT_NAME.upper()}_INTERNAL"
PLUGIN_DATA_ENV = "CLAUDE_PLUGIN_DATA"
CLAUDE_CONFIG_ENV = "CLAUDE_CONFIG_DIR"
PROJECT_DIR_ENV = "CLAUDE_PROJECT_DIR"

DEV_DIR_NAME = f".{PRODUCT_NAME}-dev"
DATABASE_NAME = f"{PRODUCT_NAME}.db"
ERROR_LOG_NAME = "capture-errors.log"
SETTINGS_NAME = "settings.toml"
SCRATCH_DIR_NAME = "scratch"
REPLAYS_DIR_NAME = "replays"
ACCEPTED_DIR_NAME = "accepted"
BACKUPS_DIR_NAME = "backups"
MODELS_DIR_NAME = "models"

# Counts text content. Stored JSON is slightly larger because of quoting.
MAX_PAYLOAD_BYTES = 8 * 1024
MAX_ERROR_LOG_BYTES = 64 * 1024
BACKFILL_BATCH_SIZE = 500

# The hook must give up quickly. A missed event is recovered later by backfill.
HOOK_BUSY_TIMEOUT_MS = 1_000
# Hooks that read git run in the background, so this delays nothing the user can see.
GIT_TIMEOUT_S = 0.5
CLI_BUSY_TIMEOUT_MS = 10_000

# A session with a newer event may still be running, so detection leaves it for later.
ACTIVE_SESSION_MINUTES = 30

PLUGIN_ROOT = Path(__file__).resolve().parents[2]


class ConfigError(Exception):
    """The environment or the settings file needs fixing by the user."""


def claude_config_dir(env: Mapping[str, str]) -> Path:
    override = env.get(CLAUDE_CONFIG_ENV)
    return Path(override) if override else Path.home() / ".claude"


def resolve_home(env: Mapping[str, str], plugin_root: Path = PLUGIN_ROOT) -> Path:
    """Return the data directory: explicit override, development checkout, then plugin data."""
    override = env.get(HOME_ENV)
    if override:
        return Path(override).expanduser().absolute()
    if _is_development_checkout(env, plugin_root):
        return plugin_root.parent / DEV_DIR_NAME
    plugin_data = env.get(PLUGIN_DATA_ENV)
    if plugin_data:
        return Path(plugin_data)
    raise ConfigError(f"No data directory found. Set {HOME_ENV} to a folder you can write to.")


def replays_dir(home: Path, env: Mapping[str, str]) -> Path:
    """Inside the data directory, unless that lies in a .claude folder. Claude Code refuses to
    edit anything there, which would spoil every replay of an installed plugin."""
    if ".claude" not in home.parts:
        return home / REPLAYS_DIR_NAME
    cache = env.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(cache) / PRODUCT_NAME / REPLAYS_DIR_NAME


def _is_development_checkout(env: Mapping[str, str], plugin_root: Path) -> bool:
    # Claude Code clones marketplaces with their .git folder, so .git alone is not proof.
    managed_by_claude = plugin_root.is_relative_to(claude_config_dir(env) / "plugins")
    return (plugin_root.parent / ".git").exists() and not managed_by_claude
