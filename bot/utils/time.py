"""Centralized studio timezone and datetime conversion helpers."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from bot.config import settings

STUDIO_TZ = ZoneInfo(settings.TIMEZONE)


def now_studio() -> datetime:
    """Return the current timezone-aware datetime in the configured studio timezone."""
    return datetime.now(tz=STUDIO_TZ)


def to_studio_tz(dt: datetime) -> datetime:
    """Convert a datetime (interpreting naive values as UTC) to STUDIO_TZ."""
    aware = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
    return aware.astimezone(STUDIO_TZ)


def studio_naive_to_utc(dt: datetime) -> datetime:
    """Convert a datetime (interpreting naive values as STUDIO_TZ) to UTC."""
    aware = dt.replace(tzinfo=STUDIO_TZ) if dt.tzinfo is None else dt
    return aware.astimezone(timezone.utc)
