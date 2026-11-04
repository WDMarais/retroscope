"""Three-bucket latency, configurable-K anchor (§2a).

queue → active_review → release_wait. The review→release boundary is the K-th
STANDING approval (K = required_approvals, default 1); a *significant* post-approval
push (churn threshold) voids standing approvals. `service` = active_review +
release_wait (derived). `time_to_approval` is always the FIRST approval (coverage
signal, never the anchor). Reviewer clocks subtract draft intervals (§2c). Missing
endpoint → None, never a defaulted 0.0 (§13 genuine-zero guard).
"""

from __future__ import annotations

from retroscope import timeutil
from retroscope.config import load_config
from retroscope.metrics.churn import is_significant_push
from retroscope.metrics.pushes import is_author_push
from retroscope.records import LatencyBuckets


def _days(hours):
    return None if hours is None else hours / 24.0


def _terminal(record, now):
    """(terminal_iso, kind, censored) where kind ∈ merged|declined|open."""
    md = record.metadata
    if md.merged_on:
        return md.merged_on, "merged", False
    if md.state == "DECLINED":
        declines = [e.timestamp for e in record.activity
                    if e.type == "state_change" and e.to_state == "DECLINED"]
        term = max(declines, key=timeutil.parse) if declines else (now or md.fetched_at)
        return term, "declined", False
    return (now or md.fetched_at), "open", True


def _first_engagement(record, author_id):
    """Earliest non-author, non-bot live comment or review event (§2a)."""
    stamps = [c.created_on for c in record.comments
              if c.is_live and c.author.id != author_id and not c.is_bot]
    stamps += [e.timestamp for e in record.activity
               if e.type in ("approval", "changes_requested")
               and e.actor.id != author_id and not e.actor.is_bot]
    return min(stamps, key=timeutil.parse) if stamps else None


def compute_buckets(record, config, now=None) -> LatencyBuckets:
    config = load_config(config)
    md = record.metadata
    author_id = md.author.id
    K = config.required_approvals
    pr_total = record.diffstat.totals.lines_changed

    draft = timeutil.draft_intervals(record)
    ready = timeutil.ready_at(record)
    weekend_win = config.weekend_window if config.exclude_weekends else None

    def span(a, b):
        """Hours a→b with draft (∪ weekend, if configured) subtracted, clamped ≥0;
        None if unbounded. The union means a weekend nested in a draft window is
        subtracted once, not twice (§2d)."""
        h = timeutil.hours_between(a, b)
        if h is None:
            return None
        excluded = list(draft)
        if weekend_win:
            excluded += timeutil.weekend_intervals(a, b, weekend_win)
        return max(0.0, h - timeutil.union_overlap_hours(a, b, excluded))

    # A PR still in draft never entered the queue (§2c) — not a censored wait.
    if md.state == "DRAFT":
        return LatencyBuckets(queue_hours=None, queue_days=None, censored=False,
                              unopened_draft=True, redraft_count=len(draft))

    terminal, kind, censored = _terminal(record, now)
    first_engagement = _first_engagement(record, author_id)

    b = LatencyBuckets(censored=censored, redraft_count=len(draft))

    # ── queue: ready → first reviewer engagement ────────────────────────────
    if first_engagement is not None:
        b.queue_hours = span(ready, first_engagement)
    else:
        b.queue_hours = span(ready, terminal)  # censored lower bound / no-engagement span
    b.queue_days = _days(b.queue_hours)

    # ── active_review / release_wait: K-th standing approval ────────────────
    if first_engagement is not None:
        timeline = []
        for e in record.activity:
            t = timeutil.parse(e.timestamp)
            if e.type == "approval" and not e.actor.is_bot and t <= timeutil.parse(terminal):
                timeline.append((t, "approval", e))
            elif is_author_push(e, author_id) and t < timeutil.parse(terminal):
                timeline.append((t, "push", e))
        timeline.sort(key=lambda x: x[0])

        standing = set()
        review_end = None
        lines_since = 0
        for t, knd, e in timeline:
            if knd == "push":
                lines_since += e.lines_added + e.lines_removed
                if is_significant_push(lines_since, pr_total):
                    standing.clear()
                    review_end = None
                    lines_since = 0
            else:  # approval
                standing.add(e.actor.id)
                lines_since = 0
                if len(standing) >= K and review_end is None:
                    review_end = e.timestamp

        if review_end is not None:
            b.active_review_hours = span(first_engagement, review_end)
            if kind == "merged":                   # ends at merge; declined never released
                b.release_wait_hours = span(review_end, terminal)
        else:
            # merged/open without reaching K standing approvals — active grows to terminal
            b.active_review_hours = span(first_engagement, terminal)
            if kind == "merged":
                b.merged_below_required_approvals = True

    b.active_review_days = _days(b.active_review_hours)
    b.release_wait_days = _days(b.release_wait_hours)

    # ── service (derived) ───────────────────────────────────────────────────
    if b.active_review_hours is not None:
        parts = [x for x in (b.active_review_hours, b.release_wait_hours) if x is not None]
        b.service_hours = sum(parts)
        b.service_days = _days(b.service_hours)

    # ── per-stat censorship: which clocks were cut off at snapshot, not ended ──
    # An open PR's queue ends at first engagement and active_review at the K-th
    # standing approval; only a clock still running at `now` is a lower bound.
    # service (active_review + release_wait) always awaits release while open.
    if censored:
        if first_engagement is None:
            b.censored_stats.append("queue_hours")
        elif review_end is None:
            b.censored_stats.append("active_review_hours")
        if b.service_hours is not None:
            b.censored_stats.append("service_hours")

    # ── time_to_approval: FIRST approval, always (coverage signal) ──────────
    approvals = [e.timestamp for e in record.activity
                 if e.type == "approval" and not e.actor.is_bot]
    if approvals:
        first_appr = min(approvals, key=timeutil.parse)
        b.time_to_approval_hours = span(ready, first_appr)
    elif censored:
        # open and unapproved: ready → now is a growing lower bound, never null
        # (settled #2). Merged/declined without approval stay None: a coverage miss.
        b.time_to_approval_hours = span(ready, terminal)
        b.censored_stats.append("time_to_approval_hours")
    b.time_to_approval_days = _days(b.time_to_approval_hours)

    # ── cycle open→merge (wall-clock, no draft subtraction) ─────────────────
    # §7: opened → merged, or opened → now while open (a growing lower bound).
    # A declined PR's open → close is not a cycle; a draft (returned above) has none.
    if kind in ("merged", "open"):
        b.cycle_open_to_merge_hours = timeutil.hours_between(md.created_on, terminal)
        b.cycle_open_to_merge_days = _days(b.cycle_open_to_merge_hours)
        if censored:
            b.censored_stats.append("cycle_open_to_merge_hours")

    # ── business-days: emitted only when configured (§15) ───────────────────
    if config.business_days is not None:
        b.queue_business_days = _days(b.queue_hours)
        b.active_review_business_days = _days(b.active_review_hours)
        b.release_wait_business_days = _days(b.release_wait_hours)
        b.service_business_days = _days(b.service_hours)

    return b
