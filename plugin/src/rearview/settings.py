"""Choices the user can change in settings.toml inside the data directory."""

import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

from rearview.config import SETTINGS_NAME, ConfigError


@dataclass(frozen=True, slots=True)
class Settings:
    judge_model: str = "haiku"
    judge_batch_size: int = 24
    # Used rarely and for harder questions: merging rules, writing them and their checks.
    writer_model: str = "sonnet"
    max_calls_per_run: int = 20
    call_timeout_s: int = 300
    # Off by default, so that a key left in the environment is never billed.
    use_api_key: bool = False
    # Two could be a coincidence. Three is a habit.
    min_cluster_size: int = 3
    # Euclidean distance between unit vectors, chosen with cluster --sweep.
    cluster_distance: float = 0.65
    # A check grades a rule only if it flags this share of the original mistakes, and at most
    # this share of ordinary turns. Otherwise a model grades the rule.
    check_min_caught: float = 0.7
    check_max_false_flags: float = 0.05
    replay_model: str = "sonnet"
    replay_cases: int = 5
    replay_runs: int = 3
    replay_parallel: int = 2
    max_replays_per_run: int = 40
    # Limits for one replay. A run that hits one without breaking the rule gets no grade.
    replay_max_turns: int = 25
    replay_timeout_s: int = 300
    replay_budget_usd: float = 0.5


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
