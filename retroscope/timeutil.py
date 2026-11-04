"""Domain-free time/interval math (LEAF).

Timestamps live in records as ISO-8601 strings (Z-suffixed); this module is the
one place that parses them to datetime for arithmetic. Durations are computed in
seconds and surfaced as hours/days by callers.
"""

from __future__ import annotations

from datetime import datetime, timezone


def parse(ts):
    """ISO-8601 (with trailing 'Z') → aware UTC datetime. None passes through."""
    if ts is None:
        return None
    if isinstance(ts, datetime):
        return ts
    s = ts.replace("Z", "+00:00") if ts.endswith("Z") else ts
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def hours_between(a, b):
    """Signed hours from `a` to `b` (both ISO strings or datetimes)."""
    da, db = parse(a), parse(b)
    if da is None or db is None:
        return None
    return (db - da).total_seconds() / 3600.0


def draft_intervals(record):
    """Reconstruct [ (start_iso, end_iso) ] windows the PR spent in draft, from
    the neutral `state_change` transitions to/from DRAFT (§2c).

    A DRAFT→OPEN transition closes a draft window that opened at either an
    OPEN→DRAFT transition or, for a PR opened in draft, at created_on. Returns []
    when the record shows no draft transitions (the common healthy case, and the
    current GitHub fallback).
    """
    md = record.metadata
    events = sorted(
        (e for e in record.activity if e.type == "state_change"),
        key=lambda e: parse(e.timestamp))

    intervals = []
    draft_start = None
    # "Opened in draft" means the PR was in draft from creation: either it is still
    # in draft, or its FIRST draft-related transition is a re-ready (DRAFT→OPEN)
    # with no earlier OPEN→DRAFT. A PR that opened OPEN and was re-drafted
    # mid-review is NOT opened-in-draft — its draft window starts at that OPEN→DRAFT
    # event, not at created_on (else the mid-review draft would be back-dated to
    # creation and over-subtracted).
    opened_in_draft = md.state == "DRAFT"
    if not opened_in_draft:
        for e in events:
            if e.to_state == "DRAFT" and e.from_state == "OPEN":
                break                                  # went OPEN→DRAFT first
            if e.to_state == "OPEN" and e.from_state == "DRAFT":
                opened_in_draft = True                 # re-readied before any re-draft
                break
    if opened_in_draft:
        draft_start = md.created_on

    for e in events:
        if e.to_state == "DRAFT" and draft_start is None:
            draft_start = e.timestamp
        elif e.to_state == "OPEN" and e.from_state == "DRAFT" and draft_start is not None:
            intervals.append((draft_start, e.timestamp))
            draft_start = None
    return intervals


def ready_at(record):
    """The instant the PR entered the review queue (§2c): backend `ready_at` hook,
    else the last DRAFT→OPEN re-ready transition, else created_on."""
    md = record.metadata
    if md.ready_at:
        return md.ready_at
    reready = [e.timestamp for e in record.activity
               if e.type == "state_change" and e.to_state == "OPEN"
               and e.from_state == "DRAFT"]
    if reready:
        return max(reready, key=parse)
    return md.created_on


def overlap_hours(start, end, intervals):
    """Total hours of [start, end] that fall inside any of `intervals`."""
    s, e = parse(start), parse(end)
    if s is None or e is None or e <= s:
        return 0.0
    total = 0.0
    for i_start, i_end in intervals:
        a, b = parse(i_start), parse(i_end)
        lo = max(s, a)
        hi = min(e, b)
        if hi > lo:
            total += (hi - lo).total_seconds() / 3600.0
    return total


def union_overlap_hours(start, end, intervals):
    """Hours of [start, end] covered by the UNION of `intervals` (overlaps counted
    once). Draft ∪ weekend is unioned before subtracting so a weekend nested in a
    draft window is never double-subtracted (§2d)."""
    s, e = parse(start), parse(end)
    if s is None or e is None or e <= s:
        return 0.0
    clipped = []
    for i_start, i_end in intervals:
        a, b = parse(i_start), parse(i_end)
        lo, hi = max(s, a), min(e, b)
        if hi > lo:
            clipped.append((lo, hi))
    if not clipped:
        return 0.0
    clipped.sort()
    total = 0.0
    cur_lo, cur_hi = clipped[0]
    for lo, hi in clipped[1:]:
        if lo <= cur_hi:
            cur_hi = max(cur_hi, hi)
        else:
            total += (cur_hi - cur_lo).total_seconds() / 3600.0
            cur_lo, cur_hi = lo, hi
    total += (cur_hi - cur_lo).total_seconds() / 3600.0
    return total


_WEEKDAY = {"MON": 0, "TUE": 1, "WED": 2, "THU": 3, "FRI": 4, "SAT": 5, "SUN": 6}


def _parse_daytime(token):
    """'SAT 00:00' → (weekday_int, hour, minute)."""
    day, clock = token.split()
    hh, mm = clock.split(":")
    return _WEEKDAY[day.upper()], int(hh), int(mm)


def weekend_intervals(start, end, window):
    """Concrete (datetime, datetime) weekend windows overlapping [start, end].

    `window` is a ``("SAT 00:00", "MON 00:00")``-style day+time pair describing a
    weekly-recurring off period (§2d). Returns [] for a falsy/non-string window so
    the default hour-tuple placeholder disables the feature rather than erroring.
    """
    from datetime import timedelta
    if not window or not isinstance(window[0], str):
        return []
    (sd, sh, sm), (ed, eh, em) = _parse_daytime(window[0]), _parse_daytime(window[1])
    s, e = parse(start), parse(end)
    if s is None or e is None:
        return []
    delta = (ed - sd) % 7
    if delta == 0 and (eh, em) <= (sh, sm):
        delta = 7
    day = s - timedelta(days=7)
    while day.weekday() != sd:
        day += timedelta(days=1)
    out, limit = [], e + timedelta(days=7)
    while day <= limit:
        ws = day.replace(hour=sh, minute=sm, second=0, microsecond=0)
        we = (ws + timedelta(days=delta)).replace(hour=eh, minute=em, second=0,
                                                  microsecond=0)
        out.append((ws, we))
        day += timedelta(days=7)
    return out
