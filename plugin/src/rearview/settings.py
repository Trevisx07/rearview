"""Choices the user can change in settings.toml inside the data directory."""

import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

from rearview.config import SETTINGS_NAME, ConfigError


@dataclass(frozen=True, slots=True)
class Settings:
    judge_model: str = "haiku"
    judge_batch_size: int = 16
    max_calls_per_run: int = 20
    call_timeout_s: int = 300
    # Off by default, so that a key left in the environment is never billed.
    use_api_key: bool = False
    # Two could be a coincidence. Three is a habit.
    min_cluster_size: int = 3


def load_settings(home: Path) -> Settings:
    path = home / SETTINGS_NAME
    if not path.exists():
        return Settings()
    try:
        values = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"{path}: {error}") from error
    known = {field.name: type(field.default) for field in fields(Settings)}
    for name, value in values.items():
        if name not in known:
            raise ConfigError(f"{path}: unknown setting {name}")
        if type(value) is not known[name] or (type(value) is int and value < 1):
            raise ConfigError(f"{path}: {name} must be a valid {known[name].__name__}")
    return Settings(**values)
