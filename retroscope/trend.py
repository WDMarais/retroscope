"""§7d Trend by created week/month — one horizon for every period.

A recent period has had less time to finish, so its plain median is biased fast (only
the quick PRs are done) or not reached. Every clock is cut at the same horizon H
after it starts — past H counts as still running at H — so each period's Kaplan–Meier
median is within H or not reached, and periods compare on equal terms. A period
whose last day + H is after `as_of` (the earliest snapshot) may not have had H yet:
it is marked incomplete, not dropped. A period the created `window` cuts holds only
some of its PRs: it is marked partial.
"""

from __future__ import annotations

import calendar
import datetime as _dt

from retroscope import stats

# (stat, label) — the trend's columns, in pipeline order
TREND_STATS = (
    ("queue_hours", "First comment"),
    ("time_to_approval_hours", "First approval"),
    ("cycle_open_to_merge_hours", "Open → merge"),
)
PERIODS = ("week", "month")
HORIZONS = (7, 30, 90)
LOW_N = 10                                  # as the aggregate's LOW_N warning (§5)


def created_trend(prs, period="week", horizon_days=30, as_of=None, window=None):
    """[{period, start, end, n, complete, partial, low_n, stats: {stat: SurvivalEstimate}}],
    first to last created period with empty ones kept; [] for no PRs. `window` is the
    inclusive created (FROM, TO) the PRs were chosen by."""
    days = sorted(p.created_on for p in prs if p.created_on)
    if not days:
        return []
    buckets = {}
    for p in prs:
        if p.created_on:
            buckets.setdefault(_start(p.created_on, period), []).append(p)
    horizon = horizon_days * 24.0
    rows = []
    start = _start(days[0], period)
    while start <= days[-1]:
        members = buckets.get(start, [])
        end = _end(start, period)
        rows.append({
            "period": start if period == "week" else start[:7],
            "start": start, "end": end, "n": len(members),
            "complete": as_of is None or _plus(end, horizon_days) <= as_of,
            "partial": window is not None and (start < window[0] or end > window[1]),
            "low_n": len(members) < LOW_N,
            "stats": {stat: _at_horizon(members, stat, horizon).model_dump(mode="json")
                      for stat, _ in TREND_STATS},
        })
        start = _plus(end, 1)
    return rows


def _at_horizon(prs, stat, horizon):
    """KM over one stat with every clock cut at `horizon` hours (censored there)."""
    durations, censored = [], []
    for p in prs:
        h = getattr(p, stat)
        if h is None:
            continue
        cut = h > horizon
        durations.append(horizon if cut else h)
        censored.append(cut or stat in p.censored_stats)
    return stats.survival(durations, censored)


def _start(day, period):
    d = _dt.date.fromisoformat(day)
    if period == "week":
        return (d - _dt.timedelta(days=d.weekday())).isoformat()
    return d.replace(day=1).isoformat()


def _end(start, period):
    d = _dt.date.fromisoformat(start)
    if period == "week":
        return (d + _dt.timedelta(days=6)).isoformat()
    return d.replace(day=calendar.monthrange(d.year, d.month)[1]).isoformat()


def _plus(day, n):
    return (_dt.date.fromisoformat(day) + _dt.timedelta(days=n)).isoformat()
