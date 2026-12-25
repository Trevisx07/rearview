"""Typed access to JSON whose shape is not guaranteed."""

from collections.abc import Mapping
from typing import TypeAlias

JsonValue: TypeAlias = "bool | int | float | str | list[JsonValue] | Mapping[str, JsonValue] | None"
JsonObject: TypeAlias = Mapping[str, JsonValue]


def get_str(source: JsonObject, key: str) -> str | None:
    """Return a non-empty string, or None for anything else."""
    value = source.get(key)
    return value if isinstance(value, str) and value else None


def get_object(source: JsonObject, key: str) -> JsonObject:
    """Return a nested object, or an empty one for anything else."""
    value = source.get(key)
    return value if isinstance(value, Mapping) else {}
