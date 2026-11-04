"""§7b Slices — one analysed cohort, narrowed before it is aggregated.

A slice is a plain filter over per-PR metrics: `aggregate(slice_prs(...))` is the
aggregate of that sub-cohort, with nothing re-labelled or re-censored. The viewer
computes per-PR metrics once and slices per view.
"""

from __future__ import annotations


def slice_prs(prs, repos=None, created=None, lenses=None):
    """The PRs matching every given filter, in cohort order.

    repos: owner/repo names; created: (FROM, TO) ISO dates, inclusive, on the PR's
    created date (§1f); lenses: {lens: label}. A lens the cohort was not analysed
    with is a KeyError, never a silently empty slice.
    """
    repos = set(repos) if repos else None
    lenses = lenses or {}
    return [p for p in prs
            if (repos is None or p.repo in repos)
            and (created is None or _in_window(p.created_on, created))
            and all(p.lenses[name] == label for name, label in lenses.items())]


def _in_window(day, created):
    return day is not None and created[0] <= day <= created[1]   # ISO dates sort as text
