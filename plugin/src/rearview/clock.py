"""One timestamp format everywhere, so that text comparison sorts correctly."""

from datetime import UTC, datetime, timedelta


def now_utc() -> str:
    return _format(datetime.now(UTC))


def normalize_timestamp(text: str) -> str:
    """Convert any ISO 8601 timestamp to UTC with milliseconds. Raises ValueError if invalid."""
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return _format(moment.astimezone(UTC))


def _format(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def minutes_before(timestamp: str, minutes: int) -> str:
    return _format(datetime.fromisoformat(timestamp) - timedelta(minutes=minutes))


def parse_since(text: str, now: datetime) -> str:
    """Accept a number of days such as 7d, or an ISO date or time in local time."""
    if text.endswith("d") and text[:-1].isdigit():
        return _format((now - timedelta(days=int(text[:-1]))).astimezone(UTC))
    return _format(datetime.fromisoformat(text).astimezone(UTC))
