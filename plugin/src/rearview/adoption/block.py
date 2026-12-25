"""Our marked block inside a text file. Everything outside the block is never touched."""

import re
from collections.abc import Sequence

from rearview.config import PRODUCT_NAME

_BEGIN = f"<!-- {PRODUCT_NAME}:begin"
_END = f"<!-- {PRODUCT_NAME}:end -->"
_BEGIN_LINE = f"{_BEGIN}. Written by {PRODUCT_NAME} apply, edits in this block are lost. -->"
# The line break before the block is ours too, so that removing it restores every byte.
_BLOCK = re.compile(
    rf"(?:\r?\n)?{re.escape(_BEGIN)}[^\r\n]*\r?\n.*?{re.escape(_END)}(?:\r?\n)?", re.DOTALL
)


class BlockError(Exception):
    """The block cannot be written or found safely."""


def format_line(rule: str) -> str:
    text = " ".join(rule.split())
    if "<!--" in text or "-->" in text:
        raise BlockError("The rule contains a comment mark and cannot be written.")
    return f"- {text}"


def set_block(text: str, rules: Sequence[str]) -> str:
    """Add the block at the end, or replace it where it stands. Without rules, remove it."""
    if not rules:
        return remove_block(text)
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = [_BEGIN_LINE, *map(format_line, rules), _END]
    block = newline.join(lines) + newline
    found = _find(text)
    if found is None:
        return f"{text}{newline if text else ''}{block}"
    start, end = found.span()
    lead = newline if start else ""
    return f"{text[:start]}{lead}{block}{text[end:]}"


def remove_block(text: str) -> str:
    found = _find(text)
    return text if found is None else text[: found.start()] + text[found.end() :]


def _find(text: str) -> re.Match[str] | None:
    marks = (text.count(_BEGIN), text.count(_END))
    if marks == (0, 0):
        return None
    found = _BLOCK.search(text)
    if marks != (1, 1) or found is None:
        raise BlockError(f"The {PRODUCT_NAME} markers are damaged. Repair or delete them by hand.")
    return found
