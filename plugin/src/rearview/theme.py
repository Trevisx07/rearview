"""The palette. No other module spells out a colour."""

CHARCOAL = "#1E1E1E"  # background
AMBER = "#E8A33D"  # highlights and rule names
GREEN = "#6BBF8A"  # a pass rate went up
RED = "#D9544D"  # a repeated mistake
GREY = "#9AA0A6"  # secondary text


def paint(text: str, colour: str, *, enabled: bool) -> str:
    """Colour text for a terminal, or return it unchanged."""
    if not enabled:
        return text
    red, green, blue = (int(colour[start : start + 2], 16) for start in (1, 3, 5))
    return f"\x1b[38;2;{red};{green};{blue}m{text}\x1b[0m"
