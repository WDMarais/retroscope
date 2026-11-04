"""Approval-round tracking + the significant-push threshold — P6 (§2b).

BUILD-STATUS: NET-NEW. A round opens at PR-ready (round 0) and again each time a
*significant* post-approval push voids the standing approval — the same push that
staleness (§2a) and reviewer re-arm (§3) key on. Cumulative post-approval lines
are what count (drip-feeding cannot evade the threshold); base-branch merges carry
zero attribution. An approval after the terminal merge is a data-quality flag, not
a round anchor.
"""

from __future__ import annotations

from retroscope import timeutil
from retroscope.config import load_config
from retroscope.metrics.churn import is_significant_push  # inclusive-cross threshold
from retroscope.metrics.pushes import is_author_push
from retroscope.records import ApprovalRound, ApprovalRounds

__all__ = ["is_significant_push", "compute_rounds"]


def compute_rounds(record, config) -> ApprovalRounds:
    config = load_config(config)
    md = record.metadata
    pr_total = record.diffstat.totals.lines_changed
    merged_t = timeutil.parse(md.merged_on) if md.merged_on else None

    rounds = [ApprovalRound(round_index=0, start=timeutil.ready_at(record))]
    approval_after_merge = False
    post_approval_lines = 0  # non-base push lines charged after the first approval

    # approvals + author pushes (§1h) in time order; approval sorts before a
    # same-instant push
    events = []
    for e in record.activity:
        if e.type == "approval" and not e.actor.is_bot:
            events.append((timeutil.parse(e.timestamp), 0, "approval", e))
        elif is_author_push(e, md.author.id):
            events.append((timeutil.parse(e.timestamp), 1, "push", e))
    events.sort(key=lambda x: (x[0], x[1]))

    cum = 0
    for t, _p, kind, e in events:
        if kind == "approval":
            if merged_t is not None and t > merged_t:
                approval_after_merge = True   # post-merge approval: flagged, not an anchor
                continue
            cur = rounds[-1]
            cur.approvals.append(e.timestamp)
            if cur.approved_at is None:
                cur.approved_at = e.timestamp
        else:  # author push
            if rounds[-1].approved_at is None:
                continue                       # pre-approval push: nothing to void
            lines = e.lines_added + e.lines_removed
            cum += lines
            post_approval_lines += lines
            if is_significant_push(cum, pr_total):
                rounds.append(ApprovalRound(round_index=len(rounds), start=e.timestamp))
                cum = 0

    return ApprovalRounds(
        rounds=rounds,
        round_count=len(rounds),
        linecount_growth_pct=_growth_pct(pr_total, post_approval_lines),
        approval_after_merge=approval_after_merge,
    )


def _growth_pct(pr_total_lines, post_approval_lines):
    """Provisional (§2b SPEC GAP — exact formula unpinned): the PR's merged linecount
    as a percentage of its linecount when first approved. 100 = no growth after
    sign-off; >100 = it kept growing across rounds. `at_first ≈ final − post-approval
    push lines`, guarded ≥1."""
    if not post_approval_lines:
        return None
    at_first = max(1, pr_total_lines - post_approval_lines)
    return 100.0 * pr_total_lines / at_first
