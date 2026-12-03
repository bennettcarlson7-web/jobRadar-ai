"""UTC helpers. Everything is stored and compared in UTC."""
from __future__ import annotations

from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def retry_after_seconds(value: str | None, *, cap: float = 3600.0) -> float | None:
    """Parse an HTTP Retry-After value (seconds, or an HTTP date) into seconds from now, capped."""
    if not value:
        return None
    try:
        return max(0.0, min(float(value), cap))
    except ValueError:
        pass
    from email.utils import parsedate_to_datetime

    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, min((when - datetime.now(UTC)).total_seconds(), cap))


def utcnow() -> datetime:
    return datetime.now(UTC)


def as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def parse_timestamp(value: object) -> datetime | None:
    """Parse ISO-8601 strings, RFC-822 strings and epoch seconds/milliseconds into aware UTC datetimes."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return as_utc(value)
    if isinstance(value, int | float):
        seconds = value / 1000 if value > 1e11 else value
        try:
            return datetime.fromtimestamp(seconds, UTC)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        s = value.strip()
        if s.isdigit():
            return parse_timestamp(int(s))
        try:
            return as_utc(datetime.fromisoformat(s.replace("Z", "+00:00")))
        except ValueError:
            pass
        try:
            return as_utc(parsedate_to_datetime(s))
        except (TypeError, ValueError):
            return None
    return None


def to_zone(dt: datetime | None, tz: str) -> datetime | None:
    if dt is None:
        return None
    try:
        return as_utc(dt).astimezone(ZoneInfo(tz))  # type: ignore[union-attr]
    except ZoneInfoNotFoundError:
        return as_utc(dt)
