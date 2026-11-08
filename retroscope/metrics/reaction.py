"""Reviewer reaction-time / blocking windows — P6 (§3).

A commit ARMS a disengaged reviewer; their next live comment/approval DISARMS; a
*significant* push (churn threshold) RE-ARMS. At most one open window per reviewer;
sub-threshold pushes inside a live burst coalesce to one engagement (the NET-NEW
correctness fix — the old model re-armed on ANY push, flooding the median with
near-0h micro-windows). Close taxonomy routes the hours:
  resolved  → response median
  censored  → unresolved_rate (lower bound, still open)
  superseded/declined → superseded_rate (PR moved on past an open window)
  stalled   → excluded (dead time)
Superseded is checked BEFORE stalled: a merge is the opposite of going quiet.
Sacred rules: a push at/after the terminal arms nobody; a push while in draft does
not arm; only the author's own push arms (§1h); bots are never armed; no commit timeline → refuse to fake blocking.
"""

from __future__ import annotations

from collections.abc import Iterator

from retroscope import timeutil
from retroscope.config import load_config
from retroscope.metrics.churn import is_significant_push
from retroscope.metrics.pushes import is_author_push
from retroscope.records import ResponseWindow, ReviewerArm


def blocking_available(record) -> bool:
    """False when the PR has no commit timeline — refuse to fake blocking (§3)."""
    return any(e.type == "push" for e in record.activity)


def _terminal(record, now):
    md = record.metadata
    if md.merged_on:
        return md.merged_on, "merged"
    if md.state == "DECLINED":
        declines = [e.timestamp for e in record.activity
                    if e.type == "state_change" and e.to_state == "DECLINED"]
        return (max(declines, key=timeutil.parse) if declines
                else (now or md.fetched_at)), "declined"
    return (now or md.fetched_at), "open"


def _in_draft(ts, draft):
    t = timeutil.parse(ts)
    return any(timeutil.parse(s) <= t < timeutil.parse(e) for s, e in draft)


def _armable(record):
    """Reviewer ids eligible for a window: assigned reviewers plus anyone who
    engages, minus bots (never armed) and the author."""
    md = record.metadata
    ids = {r.person.id for r in md.reviewers if not r.person.is_bot}
    for c in record.comments:
        if c.is_live and not c.is_bot and c.author.id != md.author.id:
            ids.add(c.author.id)
    for e in record.activity:
        if e.type in ("approval", "changes_requested") and not e.actor.is_bot \
                and e.actor.id != md.author.id:
            ids.add(e.actor.id)
    return ids


def _engagements(record, who):
    """(timestamp, kind) of each live engagement by `who`, in time order; on a tie
    comments come before approval/changes_requested events."""
    return sorted(
        [(c.created_on, "comment") for c in record.comments
         if c.is_live and not c.is_bot and c.author.id == who]
        + [(e.timestamp, e.type) for e in record.activity
           if e.type in ("approval", "changes_requested")
           and not e.actor.is_bot and e.actor.id == who],
        key=lambda x: timeutil.parse(x[0]))


def reviewer_arms(record, config, now=None, *, armed_from=None) -> Iterator[ReviewerArm]:
    """The §3 walk: each arm of each armable reviewer, reviewers in id order, arms
    in time order. The author's first push arms regardless of size; later pushes
    re-arm only when significant on lines cumulated since the last arm; no arming
    in draft or at/after the terminal. An arm still open at the terminal has
    engaged_at None.

    `armed_from` (an ISO instant) is the `since` of a narrowed record (§12a), whose
    arming pushes may predate it: it acts as an author push of no lines at that
    instant, ahead of any real push there, so every armable reviewer is armed at
    it under the same draft, terminal and assigned_at rules."""
    config = load_config(config)
    md = record.metadata
    pr_total = record.diffstat.totals.lines_changed
    draft = timeutil.draft_intervals(record)
    terminal, _kind = _terminal(record, now)
    term_t = timeutil.parse(terminal)

    # A commit's timestamp is its git committer.date (local authoring time), which can
    # predate the PR opening — a long-lived branch carries commit dates from before it
    # was ever pushed for review. A reviewer cannot be blocked before they are on the
    # hook, so an arming push is floored at that reviewer's review-request time
    # (assigned_at) when known, else at ready_at/created_on. Fixtures push post-open, so
    # this is identity there; it bites real pre-open commit dates + pre-assignment pushes.
    open_ts = md.ready_at or md.created_on
    assigned = {r.person.id: r.assigned_at for r in md.reviewers if r.assigned_at}

    def _arm_at(ts, who):
        floor = assigned.get(who) or open_ts
        if floor and timeutil.parse(ts) < timeutil.parse(floor):
            return floor
        return ts

    # arming pushes: the author's own (§1h), not in draft, strictly before terminal
    pushes = [(e.timestamp, e.lines_added + e.lines_removed) for e in record.activity
              if is_author_push(e, md.author.id)]
    if armed_from is not None:
        pushes.insert(0, (armed_from, 0))
    pushes = [(ts, lines) for ts, lines in pushes
              if not _in_draft(ts, draft) and timeutil.parse(ts) < term_t]

    for who in sorted(_armable(record)):
        # merge pushes + this reviewer's engagements; pushes sort before engagements
        # on a tie
        timeline = [(timeutil.parse(p[0]), 0, "push", p) for p in pushes]
        timeline += [(timeutil.parse(t), 1, "engage", (t, k))
                     for t, k in _engagements(record, who)]
        timeline.sort(key=lambda x: (x[0], x[1]))

        armed = False
        ever_armed = False
        arm_time = None
        cum = 0
        for _t, _o, knd, obj in timeline:
            if knd == "push":
                push_ts, lines = obj
                cum += lines
                if not armed:
                    if not ever_armed:
                        armed, ever_armed, arm_time, cum = True, True, _arm_at(push_ts, who), 0
                    elif is_significant_push(cum, pr_total):
                        armed, arm_time, cum = True, _arm_at(push_ts, who), 0
            elif armed:  # engagement disarms
                ts, engage_kind = obj
                yield ReviewerArm(reviewer=who, armed_at=arm_time, engaged_at=ts,
                                  kind=engage_kind)
                armed, arm_time, cum = False, None, 0

        if armed:
            yield ReviewerArm(reviewer=who, armed_at=arm_time)


def reviewer_windows(record, config, now=None) -> list[ResponseWindow]:
    config = load_config(config)
    if not blocking_available(record):
        return []

    md = record.metadata
    now_ts = now or md.fetched_at
    draft = timeutil.draft_intervals(record)
    terminal, kind = _terminal(record, now)
    stall_hours = config.stall_hours

    def span(a, b):
        h = timeutil.hours_between(a, b)
        if h is None:
            return None
        return max(0.0, h - timeutil.overlap_hours(a, b, draft))

    windows = []
    for arm in reviewer_arms(record, config, now):
        who, arm_time = arm.reviewer, arm.armed_at
        ever_commented = any(
            c.is_live and not c.is_bot and c.author.id == who for c in record.comments)
        if arm.engaged_at is not None:
            windows.append(ResponseWindow(
                reviewer=who, blocked_from=arm_time, hours=span(arm_time, arm.engaged_at),
                resolved=True, close_reason="resolved",
                cold=not ever_commented,
                author_commits_in_window=_author_commits(record, arm_time,
                                                         arm.engaged_at)))
        else:  # window still open at terminal → close taxonomy
            windows.append(_close_open(record, who, arm_time, kind, terminal, now_ts,
                                       stall_hours, span, ever_commented))
    return windows


def _author_commits(record, start, end):
    a, b = timeutil.parse(start), timeutil.parse(end)
    author_id = record.metadata.author.id
    return sum(1 for e in record.activity if e.type == "push"
               and e.actor.id == author_id and a < timeutil.parse(e.timestamp) <= b)


def _close_open(record, who, arm_time, kind, terminal, now_ts, stall_hours, span,
                ever_commented):
    md = record.metadata
    if kind == "merged":
        return ResponseWindow(reviewer=who, blocked_from=arm_time,
                              hours=span(arm_time, terminal), resolved=False,
                              close_reason="superseded", stalled=False,
                              cold=not ever_commented)
    if kind == "declined":
        return ResponseWindow(reviewer=who, blocked_from=arm_time,
                              hours=span(arm_time, terminal), resolved=False,
                              close_reason="declined", stalled=False,
                              cold=not ever_commented)
    # open / censored: distinguish stalled (dead) from censored (still live)
    gap = timeutil.hours_between(arm_time, now_ts)
    at = timeutil.parse(arm_time)
    silent = not any(
        timeutil.parse(e.timestamp) > at for e in record.activity if e.type == "push") \
        and not any(timeutil.parse(c.created_on) > at
                    for c in record.comments if c.is_live)
    if silent and gap is not None and gap > stall_hours:
        return ResponseWindow(reviewer=who, blocked_from=arm_time,
                              hours=span(arm_time, now_ts), resolved=False,
                              close_reason="stalled", stalled=True,
                              cold=not ever_commented)
    return ResponseWindow(reviewer=who, blocked_from=arm_time,
                          hours=span(arm_time, now_ts), resolved=False,
                          close_reason="censored", stalled=False,
                          cold=not ever_commented)
