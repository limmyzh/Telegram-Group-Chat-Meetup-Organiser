import os
import re
from datetime import datetime, timedelta
from typing import Optional

import pytz

TIMEZONE = os.getenv("TIMEZONE", "Asia/Singapore")

# strptime format pairs: (format_string, has_year)
# Applied after normalising "7pm" → "7 PM"
_FORMATS = [
    # With explicit year
    ("%d %B %Y %I %p",    True),   # 16 April 2026 7 PM
    ("%d %B %Y %I:%M %p", True),   # 16 April 2026 7:30 PM
    ("%d %b %Y %I %p",    True),   # 16 Apr 2026 7 PM
    ("%d %b %Y %I:%M %p", True),   # 16 Apr 2026 7:30 PM
    ("%d %B %Y %H:%M",    True),   # 16 April 2026 19:00
    ("%d %b %Y %H:%M",    True),   # 16 Apr 2026 19:00
    ("%Y-%m-%d %H:%M",    True),   # 2026-04-16 19:00
    ("%d/%m/%Y %H:%M",    True),   # 16/04/2026 19:00
    # Without year (will try current year, then next year)
    ("%d %B %I %p",       False),  # 16 April 7 PM
    ("%d %B %I:%M %p",    False),  # 16 April 7:30 PM
    ("%d %b %I %p",       False),  # 16 Apr 7 PM
    ("%d %b %I:%M %p",    False),  # 16 Apr 7:30 PM
    ("%d %B %H:%M",       False),  # 16 April 19:00
    ("%d %b %H:%M",       False),  # 16 Apr 19:00
    ("%d/%m %I %p",       False),  # 16/4 7 PM
    ("%d/%m %I:%M %p",    False),  # 16/4 7:30 PM
    ("%d/%m %H:%M",       False),  # 16/4 19:00
]


def _normalise(text: str) -> str:
    """Normalise common shorthand before strptime: 7pm → 7 PM, 7:30pm → 7:30 PM."""
    text = text.strip()
    # "7pm" or "7PM" → "7 PM"; "7:30pm" → "7:30 PM"
    text = re.sub(r'(\d)\s*(am|pm)\b', lambda m: m.group(1) + ' ' + m.group(2).upper(), text, flags=re.IGNORECASE)
    # Collapse multiple spaces
    text = re.sub(r'\s+', ' ', text)
    return text


def _strptime_parse(text: str) -> Optional[datetime]:
    tz = pytz.timezone(TIMEZONE)
    now = datetime.now(tz)
    normalised = _normalise(text)

    for fmt, has_year in _FORMATS:
        try:
            if has_year:
                dt = datetime.strptime(normalised, fmt)
                return tz.localize(dt)
            else:
                # Try current year first, then next year
                for year in (now.year, now.year + 1):
                    try:
                        dt = datetime.strptime(f"{normalised} {year}", fmt + " %Y")
                        aware = tz.localize(dt)
                        # Pick the first year that puts this date in the future
                        if aware > now - timedelta(hours=1):
                            return aware
                    except ValueError:
                        continue
        except ValueError:
            continue
    return None


def parse_date_input(text: str) -> Optional[datetime]:
    """
    Parse natural language date input. Tries strptime with common formats first
    (faster, more predictable), then falls back to dateparser for natural language
    like "next Saturday 7pm".
    """
    # Fast path: structured formats
    result = _strptime_parse(text)
    if result:
        return result

    # Slow path: natural language via dateparser
    try:
        import dateparser
        settings = {
            "RETURN_AS_TIMEZONE_AWARE": True,
            "TIMEZONE": TIMEZONE,
            "PREFER_DATES_FROM": "future",
        }
        return dateparser.parse(_normalise(text), settings=settings)
    except Exception:
        return None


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
