"""Narrowing a PR's raw resources to events at or after an instant T (§12a).

The input is fetch.get's segmented raw record (`metadata`, `comments`, `activity`,
`diffstat`), in the forge's own shape. Every dated row list is filtered to rows
dated at or after T, compared as instants. Metadata stays whole (the PR's identity
and state), undated rows are kept (narrowing never loses what it cannot date), and
the diffstat is kept whole: a PR's size is not an event. The result is marked
`since: T`, which the raw cache and per-PR metrics refuse.
"""

from __future__ import annotations

import copy
from datetime import datetime

from retroscope import timeutil

# segments that are never filtered
_WHOLE = ("metadata", "diffstat")


def _instant(since):
    """T as an aware datetime; naive or unparseable T is refused."""
    if isinstance(since, datetime):
        dt = since
    else:
        try:
            text = str(since)
            dt = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z")
                                        else text)
        except ValueError as exc:
            raise ValueError(f"since {since!r} is not an ISO-8601 instant") from exc
    if dt.tzinfo is None:
        raise ValueError(f"since {since!r} has no timezone; give an aware instant "
                         "(e.g. 2026-11-03T00:00:00Z)")
    return dt


def _github_date(row):
    # a commit row is dated by its committer date, as metrics/reaction.py reads it
    for key in ("created_at", "submitted_at"):
        if row.get(key):
            return row[key]
    for holder in (row.get("commit") or {}, row):
        date = (holder.get("committer") or {}).get("date")
        if date:
            return date
    return None


def _bitbucket_date(row):
    for key in ("date", "created_on"):
        if row.get(key):
            return row[key]
    # an activity row is {"<kind>": {...}}: the date sits on the one inner object
    if len(row) == 1:
        (inner,) = row.values()
        if isinstance(inner, dict):
            return inner.get("date") or inner.get("created_on")
    return None


_DATE = {"github": _github_date, "bitbucket": _bitbucket_date}


def _keep(rows, date_of, t):
    kept = []
    for row in rows:
        date = date_of(row) if isinstance(row, dict) else None
        if date is None or timeutil.parse(date) >= t:
            kept.append(row)
    return kept


def narrow(forge, resources, since):
    """The PR's raw resources narrowed to rows dated at or after `since`, a
    timezone-aware instant (datetime or ISO string): metadata whole, undated rows
    kept, diffstat whole, marked `since: T`. The input is not mutated."""
    t = _instant(since)
    date_of = _DATE[forge]
    out = {}
    for segment, value in resources.items():
        value = copy.deepcopy(value)
        if segment not in _WHOLE:
            if isinstance(value, list):
                value = _keep(value, date_of, t)
            elif isinstance(value, dict):
                value = {k: _keep(v, date_of, t) if isinstance(v, list) else v
                         for k, v in value.items()}
        out[segment] = value
    out["since"] = since if isinstance(since, str) else since.isoformat()
    return out
