import os
from datetime import datetime, timedelta
from typing import Optional

import dateparser
import pytz

TIMEZONE = os.getenv("TIMEZONE", "Asia/Singapore")


def parse_date_input(text: str) -> Optional[datetime]:
    """
    Parse natural language date input such as "14 Jun 7pm", "next Saturday 7:30pm",
    or "2026-06-14 19:00". Returns a timezone-aware datetime in the configured
    timezone, or None if the input cannot be parsed.
    """
    settings = {
        "RETURN_AS_TIMEZONE_AWARE": True,
        "TIMEZONE": TIMEZONE,
        "PREFER_DATES_FROM": "future",
        "PREFER_DAY_OF_MONTH": "first",
    }
    return dateparser.parse(text, settings=settings)


def is_future_date(dt: datetime) -> bool:
    """Returns True if dt is at least 30 minutes from now."""
    tz = pytz.timezone(TIMEZONE)
    now = datetime.now(tz)
    if dt.tzinfo is None:
        dt = tz.localize(dt)
    return (dt - now).total_seconds() > 1800


def format_datetime_label(dt: datetime) -> str:
    """Produces a human-readable label, e.g. 'Sat 14 Jun, 7:00 PM'."""
    return dt.strftime("%a %-d %b, %-I:%M %p")


def to_iso(dt: datetime) -> str:
    return dt.isoformat()


def from_iso(iso: str) -> datetime:
    return datetime.fromisoformat(iso)
