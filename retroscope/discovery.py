"""PR discovery — `find` (§13) + cohort gate (§1f).

Locate PRs across repos by ticket slug via branch naming convention. Existing
behaviour preserved; finder-strategy is a named extension point (not implemented).
"""

from __future__ import annotations

from retroscope import timeutil


def find(slug, config, strategy="branch_convention", *, scanner):
    """Return [{repo, pr_id}, …] across configured repos; [] on no match (§13).

    `scanner` is an injected repo-scanner (the I/O seam, same pattern as batch's
    fetcher/store and fetch's transport) so discovery is testable without a live
    forge. It exposes `find_prs(repo, slug, strategy) -> [pr_id]`. No matches across
    all repos yields [] — the empty result is NOT an error. Unknown strategies are a
    deferred spec gap (behaviour unpinned); `strategy` is passed through to the
    scanner untouched, not validated here.
    """
    repos = (config or {}).get("repos", [])
    return [{"repo": repo, "pr_id": pr_id}
            for repo in repos
            for pr_id in scanner.find_prs(repo, slug, strategy)]


def in_cohort(record, window_start, window_end) -> bool:
    """§1f: cohort membership is fixed at `created_on`, never `updated_on`.

    A PR belongs to the [window_start, window_end] cohort iff it was OPENED in the
    window (inclusive). A late touch (updated_on long after) must not move it in or
    out — so this reads only `metadata.created_on`.
    """
    created = timeutil.parse(record.metadata.created_on)
    return timeutil.parse(window_start) <= created <= timeutil.parse(window_end)
