"""The project calendar for bunching (§17b, 17c): timezone, window, weekdays.

An event's weekday is its instant read in one project timezone (config `timezone`,
default UTC). Window bounds are local dates, inclusive at both ends.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from retroscope import timeutil

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

_OFFSET = re.compile(r"^UTC([+-])(\d{2}):(\d{2})$")


def tz(config):
    """The tzinfo for the config's normalised `timezone` (UTC when unset)."""
    name = config.timezone
    if name is None or name == "UTC":
        return timezone.utc
    m = _OFFSET.match(name)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        return timezone(sign * timedelta(hours=int(m.group(2)), minutes=int(m.group(3))))
    return ZoneInfo(name)


def window_dates(window):
    """(first, last) local dates of a (from, to) pair of YYYY-MM-DD strings."""
    return date.fromisoformat(window[0]), date.fromisoformat(window[1])


def local_date(ts, zone):
    """The local date of an instant (ISO string or aware datetime)."""
    return timeutil.parse(ts).astimezone(zone).date()


def in_window(day, window):
    first, last = window_dates(window)
    return first <= day <= last


def weekday(day):
    """The 3-letter key of a date."""
    return DAYS[day.weekday()]


def occurrences(window):
    """How many of each weekday the window holds, Mon..Sun."""
    first, last = window_dates(window)
    counts = dict.fromkeys(DAYS, 0)
    for n in range((last - first).days + 1):
        counts[weekday(first + timedelta(days=n))] += 1
    return counts


def release_offset(day, release_day):
    """`day`'s signed distance from the release day, wrapped to -3..+3 ("R-3".."R+3",
    "R0" on the day itself); None with no release day."""
    if release_day is None:
        return None
    d = (DAYS.index(day) - DAYS.index(release_day) + 3) % 7 - 3
    return "R0" if d == 0 else f"R{d:+d}"


def end_of_local_day(day, zone):
    """The instant the local date `day` ends (the next local midnight)."""
    return datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=zone)
